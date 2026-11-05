from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from app.models import Application, JobSourceLink, SourceRun
from tests.api.conftest import NOW, add_dashboard, add_job


def add_run(
    session: Session,
    source: str,
    board: str,
    minutes: int,
    error: str | None = None,
    *,
    not_run: str | None = None,
    incomplete: str | None = None,
    dashboard_id: int | None = None,
) -> None:
    started = NOW + timedelta(minutes=minutes)
    session.add(
        SourceRun(
            source=source,
            board=board,
            started_at=started,
            finished_at=started,
            fetched=5,
            error=error,
            not_run_reason=not_run,
            incomplete_reason=incomplete,
            dashboard_id=dashboard_id,
        )
    )
    session.commit()


def test_source_runs_newest_first_with_filters(client: TestClient, session: Session) -> None:
    dashboard_id = add_dashboard(session)
    add_run(session, "greenhouse", "stripe", 0)
    add_run(session, "lever", "acme", 1, error="404")
    add_run(session, "greenhouse", "figma", 2)
    runs = client.get("/sources/runs").json()
    assert [r["board"] for r in runs] == ["figma", "acme", "stripe"]
    assert runs[1]["error"] == "404"
    assert [r["board"] for r in client.get("/sources/runs", params={"source": "lever"}).json()] == [
        "acme"
    ]
    assert [
        r["board"] for r in client.get("/sources/runs", params={"only_errors": "true"}).json()
    ] == ["acme"]
    assert client.get("/sources/runs", params={"dashboard": dashboard_id}).json() == []
    assert len(client.get("/sources/runs", params={"limit": 2}).json()) == 2
    assert client.get("/sources/runs", params={"limit": 0}).status_code == 422


def test_stats_empty(client: TestClient) -> None:
    body = client.get("/stats").json()
    assert body["total_jobs"] == 0 and body["open_jobs"] == 0
    assert body["average_score"] is None
    assert body["by_status"] == {} and body["sources"] == [] and body["problems"] == []


def test_stats(client: TestClient, session: Session) -> None:
    from app.ingest.refresh import utc_now

    a = add_job(session, 1, score=80, priority="high")
    add_job(session, 2, score=40, priority="low")
    add_job(session, 3, closed=True)
    session.add(Application(job_id=a, status="applied", updated_at=NOW))
    session.commit()
    add_run(session, "greenhouse", "stripe", 0, error="boom")
    add_run(session, "greenhouse", "stripe", 5)  # the newest run succeeded
    add_run(session, "lever", "acme", 1, error="404")

    body = client.get("/stats").json()
    assert (body["total_jobs"], body["open_jobs"]) == (3, 2)
    assert body["average_score"] == 60.0
    assert body["by_priority"] == {"high": 1, "low": 1}
    assert body["by_status"] == {"applied": 1, "new": 2}
    assert [(s["source"], s["boards"], s["ok"], s["failed"]) for s in body["sources"]] == [
        ("lever", 1, 0, 1),  # sources with failures first
        ("greenhouse", 1, 1, 0),  # stripe's newest run succeeded
    ]
    assert [(p["board"], p["state"], p["reason"]) for p in body["problems"]] == [
        ("acme", "failed", "404")
    ]
    # Per day and source, last 30 days only: add_job's links are stamped with a fixed date,
    # so move two of them relative to the real clock.
    today = utc_now()
    links = session.exec(select(JobSourceLink).order_by(col(JobSourceLink.id))).all()
    links[0].first_seen_at = today
    links[1].first_seen_at = today
    links[2].first_seen_at = today - timedelta(days=90)
    session.commit()
    found = client.get("/stats").json()["found_per_day"]
    assert found == [{"day": today.strftime("%Y-%m-%d"), "source": "greenhouse", "jobs": 2}]


def test_source_health_is_summed_up_per_source(client: TestClient, session: Session) -> None:
    for i, board in enumerate(["a", "b", "c", "d"]):
        add_run(session, "greenhouse", board, i)
    add_run(session, "greenhouse", "e", 4, error="timed out")
    add_run(session, "jooble", "all", 5, not_run="daily budget used up")
    add_run(session, "adzuna", "us", 6, incomplete="page 2 failed")
    add_run(session, "adzuna", "us", 7, error="boom", not_run="ignored")  # a failure wins

    body = client.get("/stats").json()
    summaries = {s["source"]: s for s in body["sources"]}
    assert [s["source"] for s in body["sources"]] == ["adzuna", "greenhouse", "jooble"]
    greenhouse = summaries["greenhouse"]
    assert (greenhouse["boards"], greenhouse["ok"], greenhouse["failed"]) == (5, 4, 1)
    jooble = summaries["jooble"]
    assert (jooble["ok"], jooble["not_run"], jooble["failed"]) == (0, 1, 0)
    assert summaries["adzuna"]["failed"] == 1 and summaries["adzuna"]["incomplete"] == 0
    assert [(p["source"], p["state"], p["reason"]) for p in body["problems"]] == [
        ("adzuna", "failed", "boom"),
        ("greenhouse", "failed", "timed out"),
        ("jooble", "not_run", "daily budget used up"),
    ]


def test_an_incomplete_search_is_its_own_state(client: TestClient, session: Session) -> None:
    add_run(session, "adzuna", "us", 0, incomplete="page 2 failed")
    body = client.get("/stats").json()
    assert body["sources"][0]["incomplete"] == 1
    assert body["problems"][0]["state"] == "incomplete"


def test_one_dashboards_later_success_does_not_hide_anothers_failure(
    client: TestClient, session: Session
) -> None:
    """Search sources run once per dashboard: a board is failed while any dashboard's newest run
    of it failed."""
    a, b = add_dashboard(session, "A"), add_dashboard(session, "B")
    add_run(session, "adzuna", "us", 0, error="HTTP 500", dashboard_id=a)
    add_run(session, "adzuna", "us", 5, dashboard_id=b)  # later, and fine
    body = client.get("/stats").json()
    assert (body["sources"][0]["boards"], body["sources"][0]["failed"]) == (1, 1)
    assert body["problems"][0]["reason"] == "HTTP 500"
    add_run(session, "adzuna", "us", 10, dashboard_id=a)  # A runs it again: fixed
    assert client.get("/stats").json()["problems"] == []


def test_cors_allows_the_frontend_origin_only(client: TestClient) -> None:
    ok = client.get("/health", headers={"Origin": "http://localhost:3000"})
    assert ok.headers["access-control-allow-origin"] == "http://localhost:3000"
    other = client.get("/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in other.headers
    preflight = client.options(
        "/dashboards",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "PATCH",
        },
    )
    assert preflight.status_code == 200


def test_openapi_documents_every_endpoint(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    operations = {
        (method.upper(), path) for path, methods in spec["paths"].items() for method in methods
    }
    assert operations == {
        ("GET", "/health"),
        ("GET", "/dashboards"),
        ("POST", "/dashboards"),
        ("PATCH", "/dashboards/{dashboard_id}"),
        ("DELETE", "/dashboards/{dashboard_id}"),
        ("POST", "/dashboards/{dashboard_id}/refresh"),
        ("POST", "/dashboards/{dashboard_id}/viewed"),
        ("GET", "/jobs"),
        ("GET", "/jobs/{job_id}"),
        ("PATCH", "/jobs/{job_id}/application"),
        ("POST", "/jobs/import"),
        ("GET", "/jobs/{job_id}/tailoring-guide"),
        ("POST", "/jobs/{job_id}/tailoring-guide/explain"),
        ("POST", "/jobs/{job_id}/tailor"),
        ("GET", "/jobs/{job_id}/resumes"),
        ("GET", "/resumes/{resume_id}"),
        ("GET", "/resumes/{resume_id}/download"),
        ("POST", "/scores/recompute"),
        ("PUT", "/similar-titles"),
        ("GET", "/sources/runs"),
        ("GET", "/stats"),
    }
    for path, methods in spec["paths"].items():
        for method, operation in methods.items():
            assert operation.get("summary"), f"{method} {path} has no summary"
    assert client.get("/docs").status_code == 200

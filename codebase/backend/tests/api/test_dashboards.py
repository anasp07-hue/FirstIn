from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.config import ConfigError
from tests.api.conftest import add_dashboard, add_job


def test_create_list_update_delete(client: TestClient) -> None:
    created = client.post(
        "/dashboards",
        json={"name": "  Data   roles ", "keywords": ["Data Engineer", "data engineer", "ML"]},
    )
    assert created.status_code == 201
    body = created.json()
    assert body["name"] == "Data roles"
    assert body["keywords"] == ["Data Engineer", "ML"]  # repeats dropped
    assert body["include_similar"] is True
    assert (body["open_jobs"], body["total_jobs"]) == (0, 0)

    assert [d["name"] for d in client.get("/dashboards").json()] == ["Data roles"]

    patched = client.patch(
        f"/dashboards/{body['id']}", json={"name": "Renamed", "include_similar": False}
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "Renamed"
    assert patched.json()["include_similar"] is False
    assert patched.json()["keywords"] == ["Data Engineer", "ML"]  # not sent, so unchanged

    patched = client.patch(f"/dashboards/{body['id']}", json={"keywords": ["backend"]})
    assert patched.json()["keywords"] == ["backend"]

    assert client.delete(f"/dashboards/{body['id']}").status_code == 204
    assert client.get("/dashboards").json() == []


def test_counts_open_and_total_jobs(client: TestClient, session: Session) -> None:
    dashboard_id = add_dashboard(session)
    add_job(session, 1, dashboard_id=dashboard_id)
    add_job(session, 2, dashboard_id=dashboard_id, closed=True)
    [row] = client.get("/dashboards").json()
    assert (row["open_jobs"], row["total_jobs"]) == (1, 2)


def test_delete_keeps_the_jobs(client: TestClient, session: Session) -> None:
    dashboard_id = add_dashboard(session)
    job_id = add_job(session, 1, dashboard_id=dashboard_id)
    assert client.delete(f"/dashboards/{dashboard_id}").status_code == 204
    assert client.get(f"/jobs/{job_id}").status_code == 200


def test_duplicate_name_is_409(client: TestClient, session: Session) -> None:
    add_dashboard(session, "Data")
    other = add_dashboard(session, "Other")
    response = client.post("/dashboards", json={"name": "Data", "keywords": ["x"]})
    assert response.status_code == 409
    assert "already exists" in response.json()["detail"]
    assert client.patch(f"/dashboards/{other}", json={"name": "Data"}).status_code == 409
    # Renaming to its own name is fine.
    assert client.patch(f"/dashboards/{other}", json={"name": "Other"}).status_code == 200


def test_bad_input_is_422(client: TestClient) -> None:
    assert client.post("/dashboards", json={"name": "x", "keywords": []}).status_code == 422
    assert client.post("/dashboards", json={"name": "x", "keywords": [" ", ""]}).status_code == 422
    assert client.post("/dashboards", json={"name": "   ", "keywords": ["a"]}).status_code == 422
    assert client.post("/dashboards", json={"keywords": ["a"]}).status_code == 422


def test_unknown_id_is_404(client: TestClient) -> None:
    assert client.patch("/dashboards/99", json={"name": "x"}).status_code == 404
    assert client.delete("/dashboards/99").status_code == 404
    assert client.post("/dashboards/99/refresh").status_code == 404


def test_refresh_runs_then_scores(client: TestClient, app: FastAPI, session: Session) -> None:
    dashboard_id = add_dashboard(session)
    response = client.post(f"/dashboards/{dashboard_id}/refresh")
    assert response.status_code == 200
    body = response.json()
    assert body["keywords"] == ["data engineer"]
    assert body["boards"] == []
    assert body["scoring"] is None
    assert app.state.refreshed == [dashboard_id]
    assert app.state.scored == [True]


def test_refresh_with_unreadable_config_is_503(
    client: TestClient, app: FastAPI, session: Session
) -> None:
    from app.api.deps import get_refresher

    def broken() -> object:
        def refresh(_: int) -> None:
            raise ConfigError("config.yaml: bad")

        return refresh

    app.dependency_overrides[get_refresher] = broken
    dashboard_id = add_dashboard(session)
    response = client.post(f"/dashboards/{dashboard_id}/refresh")
    assert response.status_code == 503
    assert "config.yaml" not in response.json()["detail"]  # paths stay in the log


def test_filters_are_saved_and_replaced(client: TestClient) -> None:
    filters = {"priority": ["high", "medium"], "min_score": 55, "remote": True}
    created = client.post(
        "/dashboards", json={"name": "A", "keywords": ["x"], "filters": filters}
    ).json()
    assert created["filters"]["priority"] == ["high", "medium"]
    assert created["filters"]["min_score"] == 55 and created["filters"]["source"] == []

    # A dashboard made without filters has an empty set.
    plain = client.post("/dashboards", json={"name": "B", "keywords": ["x"]}).json()
    assert plain["filters"] == {
        "priority": [],
        "min_score": None,
        "source": [],
        "status": [],
        "remote": None,
    }

    patched = client.patch(f"/dashboards/{created['id']}", json={"filters": {"status": ["saved"]}})
    assert patched.json()["filters"]["status"] == ["saved"]
    assert patched.json()["filters"]["priority"] == []  # replaced, not merged
    # Not sending filters leaves them alone.
    kept = client.patch(f"/dashboards/{created['id']}", json={"name": "A2"}).json()
    assert kept["filters"]["status"] == ["saved"]

    bad = {"filters": {"priority": ["urgent"]}}
    assert client.patch(f"/dashboards/{created['id']}", json=bad).status_code == 422


def test_new_jobs_since_last_viewed(client: TestClient, session: Session) -> None:
    from datetime import timedelta

    from sqlmodel import col, select

    from app.ingest.refresh import utc_now
    from app.models import DashboardJob

    def set_added(job_id: int, when: object) -> None:
        link = session.exec(select(DashboardJob).where(col(DashboardJob.job_id) == job_id)).one()
        link.added_at = when  # type: ignore[assignment]
        session.commit()

    dashboard_id = add_dashboard(session)
    old = add_job(session, 1, dashboard_id=dashboard_id)
    older = add_job(session, 2, dashboard_id=dashboard_id)
    add_job(session, 3, dashboard_id=dashboard_id, closed=True)  # closed jobs don't count
    [row] = client.get("/dashboards").json()
    assert (row["new_jobs"], row["last_viewed_at"]) == (2, None)  # never viewed: all are new

    viewed = client.post(f"/dashboards/{dashboard_id}/viewed")
    assert viewed.status_code == 200
    assert viewed.json()["last_viewed_at"] is not None

    # Only a job added after the visit counts as new.
    set_added(old, utc_now() - timedelta(days=1))
    set_added(older, utc_now() - timedelta(days=2))
    new = add_job(session, 4, dashboard_id=dashboard_id)
    set_added(new, utc_now() + timedelta(hours=1))
    other = add_job(session, 5, dashboard_id=dashboard_id)
    set_added(other, utc_now() - timedelta(days=1))
    [row] = client.get("/dashboards").json()
    assert row["new_jobs"] == 1
    assert client.post("/dashboards/99/viewed").status_code == 404


def test_keyword_with_a_comma_stays_one_keyword(client: TestClient) -> None:
    created = client.post(
        "/dashboards", json={"name": "A", "keywords": ["Software Engineer, Backend", " ml "]}
    ).json()
    assert created["keywords"] == ["Software Engineer, Backend", "ml"]
    patched = client.patch(f"/dashboards/{created['id']}", json={"keywords": ["a, b"]}).json()
    assert patched["keywords"] == ["a, b"]


def test_similar_titles_are_shown_and_editable(client: TestClient, session: Session) -> None:
    from app.dashboards.similar import set_titles
    from tests.api.conftest import NOW

    add_dashboard(session, "Eng", ["Software Engineer", "Data Engineer"])
    set_titles(session, "software engineer", ["Backend Engineer", "Sales Engineer"], NOW)
    [dashboard] = client.get("/dashboards").json()
    # Keyed as the dashboard spells the keyword; a keyword not asked about yet is left out.
    assert dashboard["similar_titles"] == {
        "Software Engineer": ["Backend Engineer", "Sales Engineer"]
    }

    edited = client.put(
        "/similar-titles",
        json={"keyword": "Software Engineer", "titles": ["Backend Engineer", "Engineer"]},
    )
    assert edited.status_code == 200
    assert edited.json() == {"keyword": "Software Engineer", "titles": ["Backend Engineer"]}
    [dashboard] = client.get("/dashboards").json()
    assert dashboard["similar_titles"] == {"Software Engineer": ["Backend Engineer"]}


def test_similar_titles_input_is_bounded(client: TestClient) -> None:
    too_many = {"keyword": "x", "titles": ["Some Title"] * 21}
    assert client.put("/similar-titles", json=too_many).status_code == 422
    assert client.put("/similar-titles", json={"keyword": "", "titles": []}).status_code == 422
    assert client.put("/similar-titles", json={"keyword": "   ", "titles": []}).status_code == 422
    long_title = {"keyword": "x", "titles": ["a" * 101]}
    assert client.put("/similar-titles", json=long_title).status_code == 422
    foreign = client.put(
        "/similar-titles",
        json={"keyword": "x", "titles": []},
        headers={"Origin": "https://evil.example"},
    )
    assert foreign.status_code == 403


def test_a_not_run_source_is_not_reported_as_failed(
    client: TestClient, app: FastAPI, session: Session
) -> None:
    from app.api.deps import get_refresher
    from app.ingest.refresh import BoardOutcome, RefreshReport
    from app.ingest.run import BoardResult
    from app.ingest.store import BoardCounts

    def refresher() -> object:
        def refresh(_: int) -> RefreshReport:
            report = RefreshReport(keywords=["x"])
            for result in [
                BoardResult(label="adzuna:us", source="adzuna", board="us",
                            not_run_reason="no key"),
                BoardResult(label="greenhouse:a", source="greenhouse", board="a", error="HTTP 404"),
                BoardResult(label="muse:all", source="muse", board="all",
                            incomplete_reason="read 50 of 60 pages"),
            ]:  # fmt: skip
                report.boards.append(BoardOutcome(result, BoardCounts()))
            return report

        return refresh

    app.dependency_overrides[get_refresher] = refresher
    body = client.post(f"/dashboards/{add_dashboard(session)}/refresh").json()
    assert (body["boards_ok"], body["boards_failed"], body["boards_not_run"]) == (1, 1, 1)
    assert body["boards"][0]["not_run_reason"] == "no key"
    assert body["boards"][2]["incomplete_reason"] == "read 50 of 60 pages"

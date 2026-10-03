import time
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.models import Application, DashboardJob, Job, JobSourceLink, MatchScore
from tests.api.conftest import NOW, add_dashboard, add_job


def ids(client: TestClient, **params: object) -> list[int]:
    response = client.get("/jobs", params=params)  # type: ignore[arg-type]
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


def test_default_sort_is_newest_posted_first_undated_last(
    client: TestClient, session: Session
) -> None:
    old = add_job(session, 1, posted_days_ago=10)
    undated = add_job(session, 2, posted_days_ago=None)
    new = add_job(session, 3, posted_days_ago=1)
    assert ids(client) == [new, old, undated]
    assert ids(client, sort="posted_at") == [old, new, undated]  # undated stay last


def test_row_shape(client: TestClient, session: Session) -> None:
    job_id = add_job(session, 1, score=70, priority="high", location="Seattle", remote=True)
    [item] = client.get("/jobs").json()["items"]
    assert item["id"] == job_id
    assert item["url"] == "https://example.com/1"
    assert item["sources"] == ["greenhouse"]
    assert (item["score"], item["priority"], item["status"]) == (70, "high", "new")
    assert item["closed"] is False
    assert "description" not in item


def test_filter_by_dashboard(client: TestClient, session: Session) -> None:
    a, b = add_dashboard(session, "A"), add_dashboard(session, "B")
    in_a = add_job(session, 1, dashboard_id=a)
    in_b = add_job(session, 2, dashboard_id=b)
    add_job(session, 3)
    assert ids(client, dashboard=a) == [in_a]
    assert ids(client, dashboard=b) == [in_b]
    assert len(ids(client)) == 3


def test_filter_by_priority_multi_and_score_range(client: TestClient, session: Session) -> None:
    high = add_job(session, 1, score=80, priority="high")
    medium = add_job(session, 2, score=60, priority="medium")
    low = add_job(session, 3, score=10, priority="low")
    unscored = add_job(session, 4)
    assert ids(client, priority="high") == [high]
    assert sorted(ids(client, priority=["high", "medium"])) == [high, medium]
    assert ids(client, min_score=50, sort="-score") == [high, medium]
    assert ids(client, max_score=50) == [low]
    assert unscored in ids(client)  # unscored jobs show when no score filter is used
    assert unscored not in ids(client, min_score=0)


def test_filter_by_source_remote_and_date(client: TestClient, session: Session) -> None:
    gh = add_job(session, 1, source="greenhouse", remote=True, posted_days_ago=1)
    lv = add_job(session, 2, source="lever", remote=False, posted_days_ago=40)
    assert ids(client, source="lever") == [lv]
    assert sorted(ids(client, source=["lever", "greenhouse"])) == [gh, lv]
    assert ids(client, remote="true") == [gh]
    assert ids(client, remote="false") == [lv]
    cutoff = (NOW - timedelta(days=7)).isoformat()
    assert ids(client, posted_after=cutoff) == [gh]


def test_job_on_two_sources_is_one_row(client: TestClient, session: Session) -> None:
    job_id = add_job(session, 1, source="greenhouse")
    session.add(
        JobSourceLink(
            job_id=job_id,
            source="lever",
            board="acme",
            external_id="x",
            url="https://example.com/lever",
            first_seen_at=NOW,
            last_seen_at=NOW,
        )
    )
    session.commit()
    body = client.get("/jobs", params={"source": ["greenhouse", "lever"]}).json()
    assert body["total"] == 1
    assert body["items"][0]["sources"] == ["greenhouse", "lever"]


def test_filter_by_status_new_includes_untouched(client: TestClient, session: Session) -> None:
    untouched = add_job(session, 1)
    saved = add_job(session, 2)
    session.add(Application(job_id=saved, status="saved", updated_at=NOW))
    session.commit()
    assert ids(client, status="saved") == [saved]
    assert ids(client, status="new") == [untouched]
    assert sorted(ids(client, status=["new", "saved"])) == [untouched, saved]


def test_closed_jobs_hidden_unless_asked(client: TestClient, session: Session) -> None:
    open_job = add_job(session, 1)
    closed = add_job(session, 2, closed=True)
    assert ids(client) == [open_job]
    assert sorted(ids(client, include_closed="true")) == [open_job, closed]


def test_text_search(client: TestClient, session: Session) -> None:
    a = add_job(session, 1, title="Data Engineer", company="Stripe")
    add_job(session, 2, title="Designer", company="Figma", location="Berlin")
    c = add_job(session, 3, title="Designer", company="Other")
    assert ids(client, q="data eng") == [a]
    assert ids(client, q="figma") != []
    assert ids(client, q="berlin") != []
    assert ids(client, q="Description 3") == [c]  # searches the description too
    assert ids(client, q="100%") == []  # % is a literal, not a wildcard
    assert ids(client, q="_") == []


def test_sorting_by_other_columns(client: TestClient, session: Session) -> None:
    b = add_job(session, 1, title="b", company="Zed", score=10, priority="low")
    a = add_job(session, 2, title="a", company="Acme", score=90, priority="high")
    assert ids(client, sort="company") == [a, b]
    assert ids(client, sort="-company") == [b, a]
    assert ids(client, sort="title") == [a, b]
    assert ids(client, sort="-score") == [a, b]
    assert ids(client, sort="score") == [b, a]


def test_pagination(client: TestClient, session: Session) -> None:
    created = [add_job(session, n, posted_days_ago=n) for n in range(1, 8)]  # 1 is the newest
    first = client.get("/jobs", params={"page_size": 3}).json()
    assert (first["total"], first["pages"], first["page"], first["page_size"]) == (7, 3, 1, 3)
    assert [i["id"] for i in first["items"]] == created[:3]
    last = client.get("/jobs", params={"page_size": 3, "page": 3}).json()
    assert [i["id"] for i in last["items"]] == created[6:]
    beyond = client.get("/jobs", params={"page_size": 3, "page": 9}).json()
    assert beyond["items"] == [] and beyond["total"] == 7


def test_empty_list(client: TestClient) -> None:
    body = client.get("/jobs").json()
    assert body == {"items": [], "total": 0, "page": 1, "page_size": 25, "pages": 1}


def test_bad_parameters_are_422(client: TestClient) -> None:
    for params in (
        {"sort": "salary"},
        {"sort": "-description"},
        {"page": 0},
        {"page_size": 101},
        {"priority": "urgent"},
        {"min_score": 101},
    ):
        assert client.get("/jobs", params=params).status_code == 422, params


def test_list_of_5k_jobs_is_fast(client: TestClient, session: Session) -> None:
    """Done-when: the list responds in under 300 ms with 5k jobs."""
    dashboard_id = add_dashboard(session)
    for n in range(5000):
        job = Job(
            canonical_key=f"key{n}",
            title=f"Engineer {n}",
            company=f"Company {n % 50}",
            description="x" * 3000,
            posted_at=NOW - timedelta(hours=n),
            first_seen_at=NOW,
        )
        session.add(job)
    session.flush()
    for job in session.exec(select(Job)).all():
        assert job.id is not None
        session.add(
            JobSourceLink(
                job_id=job.id,
                source="greenhouse",
                board="b",
                external_id=str(job.id),
                url="https://example.com",
                first_seen_at=NOW,
                last_seen_at=NOW,
            )
        )
        session.add(
            MatchScore(
                job_id=job.id,
                total=job.id % 100,
                priority="low",
                explanation_json={"summary": "s"},
                resume_version="r",
                config_version="c",
                job_version="j",
                scored_at=NOW,
            )
        )
        session.add(DashboardJob(dashboard_id=dashboard_id, job_id=job.id, added_at=NOW))
    session.commit()

    cases = [
        {},
        {"dashboard": dashboard_id, "priority": ["low", "high"], "sort": "-score"},
        {"q": "Engineer 49", "sort": "title"},
        {"page": 100},
    ]
    for params in cases:
        start = time.perf_counter()
        response = client.get("/jobs", params=params)
        elapsed = time.perf_counter() - start
        assert response.status_code == 200
        assert elapsed < 0.3, f"{params} took {elapsed * 1000:.0f} ms"
    assert client.get("/jobs").json()["total"] == 5000

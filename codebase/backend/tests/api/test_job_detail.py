from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, func, select

from app.models import Job, JobSourceLink
from tests.api.conftest import add_dashboard, add_job


def test_detail_has_score_breakdown_links_and_dashboards(
    client: TestClient, session: Session
) -> None:
    dashboard_id = add_dashboard(session, "Data")
    job_id = add_job(
        session,
        1,
        score=72,
        priority="high",
        dashboard_id=dashboard_id,
        salary_min=100,
        salary_currency="USD",
    )
    body = client.get(f"/jobs/{job_id}").json()
    assert body["description"] == "Description 1"
    assert body["salary_min"] == 100
    assert body["links"] == [
        {"source": "greenhouse", "board": "acme", "url": "https://example.com/1", "closed": False}
    ]
    assert body["dashboards"] == [{"id": dashboard_id, "name": "Data"}]
    assert body["score"]["total"] == 72
    assert body["score"]["priority"] == "high"
    assert body["score"]["semantic"] == 0.5
    assert body["score"]["explanation"]["summary"] == "ok"
    assert body["application"] == {
        "status": "new",
        "applied_at": None,
        "notes": "",
        "updated_at": None,
    }


def test_unscored_job_has_null_score(client: TestClient, session: Session) -> None:
    job_id = add_job(session, 1)
    assert client.get(f"/jobs/{job_id}").json()["score"] is None


def test_unknown_job_is_404(client: TestClient) -> None:
    assert client.get("/jobs/999").status_code == 404
    assert client.patch("/jobs/999/application", json={"status": "saved"}).status_code == 404


def test_patch_status_and_notes(client: TestClient, session: Session) -> None:
    job_id = add_job(session, 1)
    url = f"/jobs/{job_id}/application"
    saved = client.patch(url, json={"status": "saved"}).json()
    assert saved["status"] == "saved" and saved["applied_at"] is None

    # Notes alone leave the status alone.
    noted = client.patch(url, json={"notes": "Ask about the team"}).json()
    assert (noted["status"], noted["notes"]) == ("saved", "Ask about the team")

    # Applying stamps the date; later edits keep it.
    applied = client.patch(url, json={"status": "applied"}).json()
    assert applied["applied_at"] is not None
    again = client.patch(url, json={"status": "interviewing"}).json()
    assert again["applied_at"] == applied["applied_at"]

    # The change shows in the list and the detail.
    assert client.get(f"/jobs/{job_id}").json()["application"]["status"] == "interviewing"
    assert client.get("/jobs").json()["items"][0]["status"] == "interviewing"


def test_patch_explicit_applied_date_and_clear(client: TestClient, session: Session) -> None:
    job_id = add_job(session, 1)
    url = f"/jobs/{job_id}/application"
    body = client.patch(
        url, json={"status": "applied", "applied_at": "2026-09-01T00:00:00Z"}
    ).json()
    assert body["applied_at"].startswith("2026-09-01")
    assert client.patch(url, json={"applied_at": None}).json()["applied_at"] is None


def test_patch_rejects_unknown_status(client: TestClient, session: Session) -> None:
    job_id = add_job(session, 1)
    response = client.patch(f"/jobs/{job_id}/application", json={"status": "hired"})
    assert response.status_code == 422


IMPORT = {
    "url": "https://example.com/careers/1",
    "title": "Data Engineer Intern",
    "company": "Initech",
    "description": "Build pipelines with Python and SQL.",
    "location": "Austin, TX",
}


def test_import_creates_job_adds_to_dashboard_and_scores(
    client: TestClient, app: FastAPI, session: Session
) -> None:
    dashboard_id = add_dashboard(session)
    response = client.post("/jobs/import", json={**IMPORT, "dashboard_id": dashboard_id})
    assert response.status_code == 201
    body = response.json()
    assert body["created"] is True and body["attached"] is False
    job = body["job"]
    assert (job["title"], job["company"]) == ("Data Engineer Intern", "Initech")
    assert job["employment_type"] == "internship"
    assert job["links"][0]["source"] == "manual"
    assert job["dashboards"] == [{"id": dashboard_id, "name": "Data"}]
    assert app.state.scored == [True]
    assert client.get("/jobs", params={"dashboard": dashboard_id}).json()["total"] == 1


def test_importing_the_same_url_twice_stores_one_job(client: TestClient, session: Session) -> None:
    first = client.post("/jobs/import", json=IMPORT)
    second = client.post("/jobs/import", json=IMPORT)
    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json()["created"] is False
    assert second.json()["job"]["id"] == first.json()["job"]["id"]
    assert session.exec(select(func.count()).select_from(Job)).one() == 1


def test_import_of_a_job_already_on_a_board_attaches_to_it(
    client: TestClient, session: Session
) -> None:
    job_id = add_job(
        session, 1, title="Data Engineer Intern", company="Initech", location="Austin, TX"
    )
    session.get(Job, job_id).canonical_key = "initech|data engineer intern|austin tx"  # type: ignore[union-attr]
    session.commit()
    body = client.post("/jobs/import", json=IMPORT).json()
    assert body["job"]["id"] == job_id
    assert body["created"] is True and body["attached"] is True  # the board's details are kept
    assert {link["source"] for link in body["job"]["links"]} == {"greenhouse", "manual"}
    assert session.exec(select(func.count()).select_from(JobSourceLink)).one() == 2


def test_import_validation(client: TestClient) -> None:
    for bad in (
        {**IMPORT, "url": "javascript:alert(1)"},
        {**IMPORT, "url": "not a url"},
        {**IMPORT, "title": ""},
        {**IMPORT, "description": ""},
    ):
        assert client.post("/jobs/import", json=bad).status_code == 422, bad
    assert client.post("/jobs/import", json={**IMPORT, "dashboard_id": 99}).status_code == 404


def test_import_strips_control_characters(client: TestClient) -> None:
    body = client.post(
        "/jobs/import", json={**IMPORT, "title": "Engineer\x1b[2J", "description": "a\x00b"}
    ).json()
    assert body["job"]["title"] == "Engineer[2J"
    assert body["job"]["description"] == "ab"


def test_dates_without_a_timezone_are_taken_as_utc(client: TestClient, session: Session) -> None:
    job_id = add_job(session, 1, posted_days_ago=0)
    patched = client.patch(
        f"/jobs/{job_id}/application",
        json={"status": "applied", "applied_at": "2026-10-01T00:00:00"},
    )
    assert patched.status_code == 200
    assert patched.json()["applied_at"].startswith("2026-10-01T00:00:00")
    assert client.get("/jobs", params={"posted_after": "2026-01-01"}).status_code == 200
    assert client.get("/jobs", params={"posted_after": "2026-01-01T10:00:00"}).status_code == 200


def test_detail_returns_the_whole_description(client: TestClient, session: Session) -> None:
    # Only the label sheet shortens descriptions (for reading); the dashboard gets all of it.
    long_text = "\n".join(f"Line {n}: responsibilities and requirements" for n in range(1000))
    assert len(long_text) > 30_000
    job_id = add_job(session, 1, description=long_text)
    assert client.get(f"/jobs/{job_id}").json()["description"] == long_text

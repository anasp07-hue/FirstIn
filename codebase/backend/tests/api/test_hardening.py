"""Protections that CORS alone doesn't give (security review of Stage 5)."""

import threading

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.api.deps import get_refresher
from app.config import ConfigError
from app.ingest.refresh import RefreshReport
from app.models import Job
from tests.api.conftest import add_dashboard, add_job
from tests.api.test_job_detail import IMPORT


def test_other_hostnames_are_refused(app: FastAPI) -> None:
    # DNS rebinding: a hostile site's own name pointed at 127.0.0.1 sends its own Host header.
    with TestClient(app, base_url="http://evil.example") as foreign:
        assert foreign.get("/health").status_code == 400
    with TestClient(app, base_url="http://127.0.0.1") as local:
        assert local.get("/health").status_code == 200


def test_changes_from_a_foreign_origin_are_refused(client: TestClient, session: Session) -> None:
    dashboard_id = add_dashboard(session)
    hostile = {"Origin": "http://evil.example"}
    for method, url in (
        ("post", f"/dashboards/{dashboard_id}/refresh"),
        ("post", f"/dashboards/{dashboard_id}/viewed"),
        ("delete", f"/dashboards/{dashboard_id}"),
    ):
        response = getattr(client, method)(url, headers=hostile)
        assert response.status_code == 403, (method, url)
    assert client.get("/dashboards").json() != []  # nothing was deleted
    ours = {"Origin": "http://localhost:3000"}
    assert client.post(f"/dashboards/{dashboard_id}/viewed", headers=ours).status_code == 200
    assert client.post(f"/dashboards/{dashboard_id}/viewed").status_code == 200  # curl: no Origin


def test_second_refresh_of_the_same_dashboard_is_409(
    client: TestClient, app: FastAPI, session: Session
) -> None:
    dashboard_id = add_dashboard(session)
    started, release = threading.Event(), threading.Event()

    def slow() -> object:
        def refresh(_: int) -> RefreshReport:
            started.set()
            release.wait(5)
            return RefreshReport(keywords=[])

        return refresh

    app.dependency_overrides[get_refresher] = slow
    results: list[int] = []
    first = threading.Thread(
        target=lambda: results.append(
            client.post(f"/dashboards/{dashboard_id}/refresh").status_code
        )
    )
    first.start()
    assert started.wait(5)
    second = client.post(f"/dashboards/{dashboard_id}/refresh")
    release.set()
    first.join()
    assert second.status_code == 409
    assert results == [200]
    # Once finished, it can run again.
    app.dependency_overrides[get_refresher] = slow
    assert client.post(f"/dashboards/{dashboard_id}/refresh").status_code == 200


def test_a_failed_refresh_releases_the_guard(
    client: TestClient, app: FastAPI, session: Session
) -> None:
    dashboard_id = add_dashboard(session)

    def broken() -> object:
        def refresh(_: int) -> None:
            raise ConfigError("/Users/someone/config.yaml: bad")

        return refresh

    app.dependency_overrides[get_refresher] = broken
    for _ in range(2):  # the second call isn't a 409
        response = client.post(f"/dashboards/{dashboard_id}/refresh")
        assert response.status_code == 503
        assert "/Users" not in response.text  # the path stays in the log


def test_inputs_are_bounded(client: TestClient) -> None:
    too_many = {"name": "A", "keywords": [f"k{i}" for i in range(21)]}
    assert client.post("/dashboards", json=too_many).status_code == 422
    too_long = {"name": "A", "keywords": ["x" * 101]}
    assert client.post("/dashboards", json=too_long).status_code == 422
    assert client.get("/jobs", params={"source": [f"s{i}" for i in range(51)]}).status_code == 422
    assert (
        client.post(
            "/jobs/import", json={**IMPORT, "url": "https://e.com/" + "a" * 2100}
        ).status_code
        == 422
    )


def test_manual_import_does_not_overwrite_a_board_job(client: TestClient, session: Session) -> None:
    job_id = add_job(
        session, 1, title="Data Engineer Intern", company="Initech", location="Austin, TX"
    )
    job = session.get(Job, job_id)
    assert job is not None
    job.canonical_key = "initech|data engineer intern|austin tx"
    job.description = "The board's own description"
    session.commit()
    body = client.post("/jobs/import", json=IMPORT).json()
    assert body["job"]["id"] == job_id
    assert body["job"]["description"] == "The board's own description"

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session

from app.main import create_app
from tests.api.conftest import add_job
from tests.api.test_tailoring import LISTING, make_config
from tests.fakes import FakeProvider


def test_recompute_runs_the_scorer(client: TestClient, app: FastAPI) -> None:
    response = client.post("/scores/recompute")
    assert response.status_code == 200
    assert response.json() == {"scoring": None}
    assert app.state.scored == [True]


def test_recompute_makes_a_stale_score_current(engine: Engine, session: Session) -> None:
    job = add_job(session, 1, description=LISTING, score=70)  # versions "r", "c", "j": stale
    app = create_app(engine=engine, config=make_config(), llm=FakeProvider())
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get(f"/jobs/{job}/tailoring-guide").json()["score_current"] is False
        assert client.post("/scores/recompute").json() == {"scoring": None}
        assert client.get(f"/jobs/{job}/tailoring-guide").json()["score_current"] is True


def test_recompute_reports_an_unreadable_resume(engine: Engine, tmp_path: Path) -> None:
    missing = tmp_path / "private" / "resume.yaml"
    app = create_app(engine=engine, config=make_config(missing), llm=FakeProvider())
    with TestClient(app, base_url="http://localhost") as client:
        scoring = client.post("/scores/recompute").json()["scoring"]
    assert scoring.startswith("not scored")
    assert "private" not in scoring


def test_other_websites_cant_rescore(client: TestClient) -> None:
    response = client.post("/scores/recompute", headers={"Origin": "http://evil.example"})
    assert response.status_code == 403

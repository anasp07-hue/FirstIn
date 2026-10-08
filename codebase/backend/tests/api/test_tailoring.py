"""/jobs/{id}/tailoring-guide and /explain. The resume is the committed example file, never
anything under data/private/."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.api import tailoring
from app.config import AppConfig, ScoringConfig
from app.llm import LLMOutputError
from app.main import create_app
from app.models import Job, MatchScore
from app.scoring.context import job_version
from app.scoring.service import load_context
from tests.api.conftest import add_job
from tests.fakes import FakeProvider
from tests.scoring.helpers import SKILLS_FILE

EXAMPLE = SKILLS_FILE.parent / "master_resume.example.yaml"
LISTING = """Requirements:
- Python and Postgres
- Apache Kafka
Nice to have:
- Docker
"""
REPLY = {
    "suggestions": [
        {"text": "Lead with your ingestion service bullet.", "refers_to": ["E1.1"]},
        {"text": "Add Kafka to your skills."},
    ]
}


def make_config(resume_path: Path = EXAMPLE) -> AppConfig:
    return AppConfig(resume_path=resume_path, scoring=ScoringConfig(skills_file=SKILLS_FILE))


@pytest.fixture
def llm() -> FakeProvider:
    return FakeProvider(replies={"tailoring_explain": REPLY})


@pytest.fixture
def app(engine: Engine, llm: FakeProvider) -> FastAPI:
    return create_app(engine=engine, config=make_config(), llm=llm)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, base_url="http://localhost") as client:
        yield client


@pytest.fixture
def job_id(session: Session) -> int:
    return add_job(session, 1, description=LISTING)


def test_guide_for_an_unscored_job(client: TestClient, job_id: int) -> None:
    body = client.get(f"/jobs/{job_id}/tailoring-guide").json()
    assert body["score_current"] is None
    guide = body["guide"]
    assert [hit["skill"] for hit in guide["matched"]] == ["Python", "PostgreSQL", "Docker"]
    assert guide["gaps"] == ["Apache Kafka"]
    assert guide["wording"] == [
        {"skill": "PostgreSQL", "listing_says": "Postgres", "resume_says": ["PostgreSQL"]}
    ]
    assert guide["bullets"][0]["bullets"][0]["ref"] == "E1.1"


def test_a_score_from_an_older_resume_is_flagged(
    client: TestClient, session: Session, llm: FakeProvider
) -> None:
    stale = add_job(session, 1, description=LISTING, score=70)  # versions "r", "c", "j"
    assert client.get(f"/jobs/{stale}/tailoring-guide").json()["score_current"] is False

    ctx = load_context(make_config(), llm)
    score = session.exec(select(MatchScore).where(MatchScore.job_id == stale)).one()
    score.resume_version = ctx.resume_version
    score.config_version = ctx.config_version
    job = session.get(Job, stale)
    assert job is not None
    score.job_version = job_version(job)
    session.add(score)
    session.commit()
    assert client.get(f"/jobs/{stale}/tailoring-guide").json()["score_current"] is True

    # Scored while Ollama was down: the scorer would redo it, so the guide says so too.
    score.semantic = None
    session.add(score)
    session.commit()
    assert client.get(f"/jobs/{stale}/tailoring-guide").json()["score_current"] is False


def test_unknown_job(client: TestClient) -> None:
    assert client.get("/jobs/999/tailoring-guide").status_code == 404
    assert client.post("/jobs/999/tailoring-guide/explain").status_code == 404


def test_missing_resume_is_a_503_without_the_path(
    engine: Engine, session: Session, tmp_path: Path
) -> None:
    job = add_job(session, 1, description=LISTING)
    missing = tmp_path / "secret-folder" / "resume.yaml"
    app = create_app(engine=engine, config=make_config(missing), llm=FakeProvider())
    with TestClient(app, base_url="http://localhost") as client:
        for response in (
            client.get(f"/jobs/{job}/tailoring-guide"),
            client.post(f"/jobs/{job}/tailoring-guide/explain"),
        ):
            assert response.status_code == 503
            assert "secret-folder" not in response.text
            assert "app.resume check" in response.json()["detail"]


def test_explain_returns_checked_suggestions(
    client: TestClient, job_id: int, llm: FakeProvider
) -> None:
    response = client.post(f"/jobs/{job_id}/tailoring-guide/explain")
    assert response.status_code == 200
    body = response.json()
    assert body["model"] == "fake-gen"
    assert body["dropped"] == 1  # the Kafka one
    [suggestion] = body["suggestions"]
    assert suggestion["refers_to"][0]["text"].startswith("Built a Python ingestion service")
    [(purpose, _, user)] = llm.prompts
    assert purpose == "tailoring_explain"
    assert "<job_posting>" in user


def test_explain_with_the_model_down(engine: Engine, job_id: int) -> None:
    app = create_app(engine=engine, config=make_config(), llm=FakeProvider())  # no canned reply
    with TestClient(app, base_url="http://localhost") as client:
        response = client.post(f"/jobs/{job_id}/tailoring-guide/explain")
    assert response.status_code == 503
    assert response.json()["detail"] == "no canned reply for tailoring_explain"


class GarbledProvider(FakeProvider):
    def generate_json(self, *args: object, **kwargs: object) -> object:  # type: ignore[override]
        raise LLMOutputError('reply cut off at 700 tokens: {"sugg')


def test_explain_with_an_unusable_reply(engine: Engine, job_id: int) -> None:
    app = create_app(engine=engine, config=make_config(), llm=GarbledProvider())
    with TestClient(app, base_url="http://localhost") as client:
        response = client.post(f"/jobs/{job_id}/tailoring-guide/explain")
    assert response.status_code == 503
    assert response.json()["detail"] == "the model's reply couldn't be used; try again"


def test_one_explanation_at_a_time(client: TestClient, job_id: int) -> None:
    assert tailoring._explaining.acquire(blocking=False)
    try:
        response = client.post(f"/jobs/{job_id}/tailoring-guide/explain")
    finally:
        tailoring._explaining.release()
    assert response.status_code == 409
    assert client.post(f"/jobs/{job_id}/tailoring-guide/explain").status_code == 200


def test_other_websites_cant_run_the_model(client: TestClient, job_id: int) -> None:
    response = client.post(
        f"/jobs/{job_id}/tailoring-guide/explain", headers={"Origin": "http://evil.example"}
    )
    assert response.status_code == 403


def test_a_busy_explain_answers_409_before_reading_the_resume(
    engine: Engine, job_id: int, tmp_path: Path
) -> None:
    app = create_app(engine=engine, config=make_config(tmp_path / "gone.yaml"), llm=FakeProvider())
    assert tailoring._explaining.acquire(blocking=False)
    try:
        with TestClient(app, base_url="http://localhost") as client:
            response = client.post(f"/jobs/{job_id}/tailoring-guide/explain")
    finally:
        tailoring._explaining.release()
    assert response.status_code == 409

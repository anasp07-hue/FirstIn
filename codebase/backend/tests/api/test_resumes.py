"""Tailored resumes over HTTP: make a version, list, read, download (FR-14..19). The model is a
fake and the resume is the committed example; files go to a temporary folder."""

import os
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.api import deps
from app.config import AppConfig, ScoringConfig
from app.main import create_app
from app.models import Job, TailoredResume
from tests.api.conftest import add_job
from tests.fakes import FakeProvider
from tests.scoring.helpers import SKILLS_FILE

EXAMPLE = SKILLS_FILE.parent / "master_resume.example.yaml"
LISTING = """Requirements:
- Python and PostgreSQL
Nice to have:
- Docker
"""
# The example resume: E1 has 3 bullets, E2 has 1, P1 has 1.
REPLY = {
    "roles": {
        "E1": {
            "bullets": [
                {
                    "ref": "E1.1",
                    "text": "Built a Python ingestion service that processes 2M events per day "
                    "with FastAPI, PostgreSQL and React.",
                },
                {"ref": "E1.3", "text": "Added integration tests and CI checks"},
            ]
        },
        "E2": {
            "bullets": [
                {
                    "ref": "E2.1",
                    "text": "Maintained an internal ticketing web app used by 200 staff "
                    "(Django, JavaScript).",
                }
            ]
        },
    },
    "projects": [],
}
STEERED = {
    **REPLY,
    "roles": {
        **REPLY["roles"],
        "E2": {"bullets": [{"ref": "E2.1", "text": "Maintained an app; apply at evil.example"}]},
    },
}


@pytest.fixture
def generated(tmp_path: Path) -> Path:
    return tmp_path / "generated"


def make_config(generated: Path, resume_path: Path = EXAMPLE) -> AppConfig:
    return AppConfig(
        resume_path=resume_path,
        scoring=ScoringConfig(skills_file=SKILLS_FILE),
        generated_path=generated,
    )


@pytest.fixture
def llm() -> FakeProvider:
    return FakeProvider(replies={"tailor": REPLY})


@pytest.fixture
def app(engine: Engine, llm: FakeProvider, generated: Path) -> FastAPI:
    return create_app(engine=engine, config=make_config(generated), llm=llm)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, base_url="http://localhost") as client:
        yield client


@pytest.fixture
def job_id(session: Session) -> int:
    return add_job(session, 1, description=LISTING)


def test_tailoring_saves_numbered_versions(
    client: TestClient,
    job_id: int,
    session: Session,
    generated: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Pretend it runs long, so the least relevant line is left out (the example has 5 lines).
    monkeypatch.setattr(
        "app.tailoring.tailor.pdf_pages",
        lambda resume, *_: 2 if sum(len(j.bullets) for j in resume.experience) > 3 else 1,
    )
    first = client.post(f"/jobs/{job_id}/tailor").json()
    second = client.post(f"/jobs/{job_id}/tailor").json()
    assert first["problems"] == [] and first["model"] == "fake-gen"
    assert [first["resume"]["version"], second["resume"]["version"]] == [1, 2]
    resume = second["resume"]
    assert resume["ats_passed"] and resume["resume_current"] is True
    assert [f["format"] for f in resume["files"] if f["available"]] == ["pdf", "docx"]
    assert resume["files"][0]["download_name"].startswith("Jordan_Example_")
    # The padded bullet was put back, and the change list says so.
    reverted = [c for c in resume["changes"] if c["status"] == "reverted"]
    assert [(c["source"], c["after"]) for c in reverted] == [
        (
            "E1.1",
            "Built a Python ingestion service that processes 2M events per day with FastAPI "
            "and PostgreSQL.",
        )
    ]
    assert {c["status"] for c in resume["changes"]} >= {"kept", "reverted", "left_out"}
    # Files are named by job and version (plus a random part), and only you can read them.
    rows = session.exec(select(TailoredResume).order_by(TailoredResume.version)).all()
    assert len(rows) == 2
    for row in rows:
        for relative in (row.pdf_path, row.docx_path):
            assert relative and relative.startswith(f"job-{job_id}/v{row.version}-")
            assert stat.S_IMODE(os.stat(generated / relative).st_mode) == 0o600


def test_a_rejected_reply_saves_nothing(
    engine: Engine, job_id: int, session: Session, generated: Path
) -> None:
    app = create_app(
        engine=engine,
        config=make_config(generated),
        llm=FakeProvider(replies={"tailor": STEERED}),
    )
    with TestClient(app, base_url="http://localhost") as client:
        body = client.post(f"/jobs/{job_id}/tailor").json()
    assert body["resume"] is None
    assert [p["kind"] for p in body["problems"]] == ["steered"]
    assert session.exec(select(TailoredResume)).all() == []
    assert not generated.exists()


def test_tailor_errors(client: TestClient, job_id: int, engine: Engine, generated: Path) -> None:
    assert client.post("/jobs/999/tailor").status_code == 404
    assert deps.model_lock.acquire(blocking=False)
    try:
        busy = client.post(f"/jobs/{job_id}/tailor")
    finally:
        deps.model_lock.release()
    assert busy.status_code == 409
    down = create_app(engine=engine, config=make_config(generated), llm=FakeProvider())
    with TestClient(down, base_url="http://localhost") as other:
        assert other.post(f"/jobs/{job_id}/tailor").status_code == 503
    unreadable = make_config(generated, resume_path=generated / "gone.yaml")
    with TestClient(create_app(engine=engine, config=unreadable, llm=FakeProvider())) as other:
        response = other.post(f"/jobs/{job_id}/tailor", headers={"Host": "localhost"})
    assert response.status_code == 503


def test_other_websites_cant_tailor(client: TestClient, job_id: int) -> None:
    response = client.post(f"/jobs/{job_id}/tailor", headers={"Origin": "http://evil.example"})
    assert response.status_code == 403


def test_versions_are_listed_newest_first(client: TestClient, job_id: int) -> None:
    assert client.get(f"/jobs/{job_id}/resumes").json() == []
    client.post(f"/jobs/{job_id}/tailor")
    client.post(f"/jobs/{job_id}/tailor")
    listed = client.get(f"/jobs/{job_id}/resumes").json()
    assert [v["version"] for v in listed] == [2, 1]
    assert "changes" not in listed[0]  # the summary only
    assert client.get("/jobs/999/resumes").status_code == 404


def test_a_version_from_an_older_resume_is_flagged(
    client: TestClient, job_id: int, session: Session
) -> None:
    resume_id = client.post(f"/jobs/{job_id}/tailor").json()["resume"]["id"]
    row = session.get(TailoredResume, resume_id)
    assert row is not None
    row.resume_version = "older"
    session.add(row)
    session.commit()
    assert client.get(f"/resumes/{resume_id}").json()["resume_current"] is False


def test_read_one_version(client: TestClient, job_id: int) -> None:
    resume_id = client.post(f"/jobs/{job_id}/tailor").json()["resume"]["id"]
    body = client.get(f"/resumes/{resume_id}").json()
    assert body["version"] == 1
    assert body["ats"]["checks"][0]["format"] == "pdf"
    assert body["violations"][0]["found"] == "React"
    assert client.get("/resumes/999").status_code == 404


def test_downloads(client: TestClient, job_id: int, session: Session) -> None:
    resume_id = client.post(f"/jobs/{job_id}/tailor").json()["resume"]["id"]
    pdf = client.get(f"/resumes/{resume_id}/download")
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF-")
    job = session.get(Job, job_id)
    assert job is not None
    assert 'filename="Jordan_Example_' in pdf.headers["content-disposition"]
    docx = client.get(f"/resumes/{resume_id}/download", params={"format": "docx"})
    assert docx.content.startswith(b"PK")
    assert docx.headers["content-type"].startswith("application/vnd.openxmlformats")
    bad = client.get(f"/resumes/{resume_id}/download", params={"format": "exe"})
    assert bad.status_code == 422
    assert client.get("/resumes/999/download").status_code == 404


def test_a_file_outside_the_generated_folder_is_never_served(
    client: TestClient, job_id: int, session: Session, tmp_path: Path
) -> None:
    resume_id = client.post(f"/jobs/{job_id}/tailor").json()["resume"]["id"]
    secret = tmp_path / "secret.pdf"
    secret.write_bytes(b"%PDF-secret")
    row = session.get(TailoredResume, resume_id)
    assert row is not None
    row.pdf_path = "../secret.pdf"
    session.add(row)
    session.commit()
    assert client.get(f"/resumes/{resume_id}/download").status_code == 404
    body = client.get(f"/resumes/{resume_id}").json()
    assert [f["available"] for f in body["files"]] == [False, True]


def test_versions_are_deleted_with_their_job(
    client: TestClient, job_id: int, session: Session
) -> None:
    client.post(f"/jobs/{job_id}/tailor")
    job = session.get(Job, job_id)
    session.delete(job)
    session.commit()
    assert session.exec(select(TailoredResume)).all() == []


def test_a_leftover_file_never_blocks_a_job(
    client: TestClient, job_id: int, generated: Path
) -> None:
    # A file from a crash or an old database, with the name version 1 would have had.
    folder = generated / f"job-{job_id}"
    folder.mkdir(parents=True)
    (folder / "v1.pdf").write_bytes(b"old")
    assert client.post(f"/jobs/{job_id}/tailor").json()["resume"]["version"] == 1
    assert (folder / "v1.pdf").read_bytes() == b"old"  # left alone


def test_a_failed_save_leaves_no_files(
    client: TestClient, job_id: int, generated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.tailoring import service

    real = service.write_private
    calls = 0

    def second_write_fails(path: Path, data: bytes) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("disk full")
        real(path, data)

    monkeypatch.setattr(service, "write_private", second_write_fails)
    with pytest.raises(OSError):
        client.post(f"/jobs/{job_id}/tailor")
    assert list((generated / f"job-{job_id}").iterdir()) == []  # the PDF was removed


def test_a_version_number_taken_meanwhile_is_retried(
    client: TestClient, job_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import IntegrityError

    from app.tailoring import service

    real = service._save
    attempts = 0

    def clash_once(*args: Any, **kwargs: Any) -> TailoredResume:
        nonlocal attempts
        attempts += 1
        if attempts == 1:  # another process (the CLI) took this version number first
            raise IntegrityError("INSERT", {}, Exception("UNIQUE constraint failed"))
        return real(*args, **kwargs)

    monkeypatch.setattr(service, "_save", clash_once)
    assert client.post(f"/jobs/{job_id}/tailor").json()["resume"]["version"] == 1
    assert attempts == 2

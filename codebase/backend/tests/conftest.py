"""Shared fixtures. `engine` is a fresh database file per test, built straight from the models
(fast). tests/db/test_migrations.py checks that the migrations build exactly the same schema,
so this shortcut can't drift from what users actually get.

Two guards run for every test: no real network requests (fixtures and fakes only, so tests
pass with Ollama off and the Wi-Fi down), and your own `.env` is ignored, so a local
LLM_PROVIDER=claude can't change test results.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine
from sqlmodel import Session, SQLModel

import app.models  # noqa: F401  (registers every table)
import app.settings
from app.db import make_engine

ENV_NAMES = [
    "LLM_PROVIDER",
    "OLLAMA_MODEL",
    "EMBED_MODEL",
    "ADZUNA_APP_ID",
    "ADZUNA_APP_KEY",
    "JOOBLE_API_KEY",
    "MUSE_API_KEY",
]


def _refuse(*_: Any, **__: Any) -> Any:
    raise RuntimeError("tests must not make live HTTP requests; use httpx.MockTransport or a fake")


@pytest.fixture(autouse=True)
def no_live_http(monkeypatch: pytest.MonkeyPatch) -> None:
    # Only the real network transports; MockTransport and FastAPI's TestClient use their own.
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _refuse)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _refuse)


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(app.settings, "ENV_FILE", tmp_path / "no.env")
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = make_engine(tmp_path / "test.db")
    SQLModel.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        yield session

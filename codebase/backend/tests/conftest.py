"""Shared fixtures. `engine` is a fresh database file per test, built straight from the models
(fast). tests/db/test_migrations.py checks that the migrations build exactly the same schema,
so this shortcut can't drift from what users actually get.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, SQLModel

import app.models  # noqa: F401  (registers every table)
from app.db import make_engine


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

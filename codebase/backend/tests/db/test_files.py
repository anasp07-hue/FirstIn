"""The database file is private, and an existing database is backed up before it's migrated."""

import stat
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlmodel import Session, select

from app.db import backup_database, make_engine, upgrade_to_head
from app.models import Dashboard

NOW = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_a_new_database_and_its_folder_are_private(tmp_path: Path) -> None:
    path = tmp_path / "private" / "auto_job.db"
    make_engine(path).dispose()
    assert mode(path) == 0o600
    assert mode(path.parent) == 0o700


def test_an_existing_database_is_made_private(tmp_path: Path) -> None:
    path = tmp_path / "auto_job.db"
    path.touch(mode=0o644)
    make_engine(path).dispose()
    assert mode(path) == 0o600


def test_a_fresh_database_needs_no_backup(tmp_path: Path) -> None:
    path = tmp_path / "auto_job.db"
    assert upgrade_to_head(path) is None
    assert upgrade_to_head(path) is None  # already current
    assert list(tmp_path.glob("*.bak-*")) == []


def test_a_database_behind_the_latest_migration_is_backed_up_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "auto_job.db"
    upgrade_to_head(path)
    engine = make_engine(path)
    with Session(engine) as session:
        session.add(Dashboard(name="Data", keywords=["data engineer"], created_at=NOW))
        session.commit()
    engine.dispose()

    # Pretend the database is one migration behind.
    monkeypatch.setattr("app.db._current_revision", lambda _path: "0000")
    backup = upgrade_to_head(path)

    assert backup == tmp_path / "auto_job.db.bak-0000"
    assert mode(backup) == 0o600
    copy = make_engine(backup)
    with Session(copy) as session:
        assert [d.name for d in session.exec(select(Dashboard)).all()] == ["Data"]
    copy.dispose()


def test_backup_names_include_the_revision(tmp_path: Path) -> None:
    path = tmp_path / "auto_job.db"
    upgrade_to_head(path)
    assert backup_database(path, "0001").name == "auto_job.db.bak-0001"

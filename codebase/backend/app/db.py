"""The SQLite database: opening it and bringing its schema up to date.

There's no global session. Functions that touch the database take a `Session` argument, and the
caller (a CLI now, a FastAPI dependency in Stage 5) opens one. That's dependency injection: tests
pass a session on a throwaway database instead.
"""

import os
import sqlite3
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, event, pool

BACKEND_DIR = Path(__file__).resolve().parents[1]


def sqlite_url(path: Path) -> str:
    return f"sqlite:///{path}"


def _enable_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
    # SQLite ignores foreign keys unless each connection turns them on. Without this,
    # ON DELETE CASCADE silently does nothing and a link can point at a job that doesn't exist.
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def _prepare_file(path: Path) -> None:
    """Create the database's folder and file readable only by you (0700 / 0600).

    The database holds your job search, and later your notes and application status, so other
    accounts on the same Mac shouldn't read it. SQLite's side files (-journal, -wal) copy the
    database file's permissions. An existing folder is left as it is, since it might be one you
    chose for other things too.
    """
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    os.chmod(path, 0o600)


def make_engine(path: Path) -> Engine:
    """An engine for the database file at `path`, creating it (privately) if needed."""
    _prepare_file(path)
    engine = create_engine(sqlite_url(path))
    event.listen(engine, "connect", _enable_foreign_keys)
    return engine


def alembic_config(path: Path) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    config.set_main_option("sqlalchemy.url", sqlite_url(path))
    # Keep Alembic's INFO lines out of the CLI output; `uv run alembic ...` still shows them.
    config.attributes["configure_logger"] = False
    return config


def _current_revision(path: Path) -> str | None:
    engine = create_engine(sqlite_url(path), poolclass=pool.NullPool)
    try:
        with engine.connect() as connection:
            return MigrationContext.configure(connection).get_current_revision()
    finally:
        engine.dispose()


def backup_database(path: Path, suffix: str) -> Path:
    """Copy the database next to itself, e.g. auto_job.db.bak-0001.

    Uses SQLite's backup API rather than a file copy, so the copy is consistent even if something
    else has the database open.
    """
    target = path.with_name(f"{path.name}.bak-{suffix}")
    _prepare_file(target)
    source, destination = sqlite3.connect(path), sqlite3.connect(target)
    try:
        source.backup(destination)
    finally:
        source.close()
        destination.close()
    return target


def upgrade_to_head(path: Path) -> Path | None:
    """Apply any migrations the database doesn't have yet (the same as `alembic upgrade head`).

    The CLIs call this on start, so people who clone the repo never run Alembic themselves.
    Before changing a database that already has data, it's backed up, so a faulty migration
    can't lose anything for good. Returns the backup's path, or None if none was made.
    """
    _prepare_file(path)
    config = alembic_config(path)
    current = _current_revision(path)
    if current == ScriptDirectory.from_config(config).get_current_head():
        return None
    backup = backup_database(path, current) if current is not None else None
    command.upgrade(config, "head")
    return backup


def open_database(path: Path) -> Engine:
    """Upgrade the database to the latest schema, then return an engine for it."""
    upgrade_to_head(path)
    return make_engine(path)

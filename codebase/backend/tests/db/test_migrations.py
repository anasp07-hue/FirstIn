"""Migrations upgrade and downgrade cleanly, and build exactly the schema the models describe."""

from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect
from sqlmodel import SQLModel

import app.models  # noqa: F401
from app.db import alembic_config, sqlite_url, upgrade_to_head

TABLES = {
    "job",
    "job_source_link",
    "dashboard",
    "dashboard_job",
    "source_run",
    "match_score",
    "embedding",
    "application",
    "llm_call",
    "job_type_guess",
    "similar_title",
    "tailored_resume",
    "source_call_count",
    "search_watermark",
}
LLM_CACHES = {"job_type_guess", "similar_title"}
TAILORED = {"tailored_resume"}
SEARCH = {"source_call_count", "search_watermark"}


def _tables(path: Path) -> set[str]:
    engine = create_engine(sqlite_url(path))
    try:
        return set(inspect(engine).get_table_names()) - {"alembic_version"}
    finally:
        engine.dispose()


def test_upgrade_downgrade_upgrade(tmp_path: Path) -> None:
    path = tmp_path / "data" / "private" / "auto_job.db"  # folder doesn't exist yet
    upgrade_to_head(path)
    assert _tables(path) == TABLES

    command.downgrade(alembic_config(path), "base")
    assert _tables(path) == set()

    upgrade_to_head(path)
    assert _tables(path) == TABLES


def test_upgrading_twice_is_a_no_op(tmp_path: Path) -> None:
    path = tmp_path / "auto_job.db"
    upgrade_to_head(path)
    upgrade_to_head(path)
    assert _tables(path) == TABLES


def test_migrations_match_the_models(tmp_path: Path) -> None:
    # Catches a model change that was never given a migration.
    path = tmp_path / "auto_job.db"
    upgrade_to_head(path)
    engine = create_engine(sqlite_url(path))
    try:
        with engine.connect() as connection:
            context = MigrationContext.configure(connection, opts={"compare_type": True})
            assert compare_metadata(context, SQLModel.metadata) == []
    finally:
        engine.dispose()


def _dashboard_columns(path: Path) -> set[str]:
    engine = create_engine(sqlite_url(path))
    try:
        return {column["name"] for column in inspect(engine).get_columns("dashboard")}
    finally:
        engine.dispose()


def _columns(path: Path, table: str) -> set[str]:
    engine = create_engine(sqlite_url(path))
    try:
        return {column["name"] for column in inspect(engine).get_columns(table)}
    finally:
        engine.dispose()


def test_one_step_down_puts_back_only_the_llm_cost_column(tmp_path: Path) -> None:
    path = tmp_path / "auto_job.db"
    upgrade_to_head(path)
    before = _columns(path, "llm_call")
    assert "cost_usd" not in before
    command.downgrade(alembic_config(path), "-1")
    assert _tables(path) == TABLES
    assert _columns(path, "llm_call") == before | {"cost_usd"}


def test_down_to_0008_drops_only_the_search_tables_and_columns(tmp_path: Path) -> None:
    path = tmp_path / "auto_job.db"
    upgrade_to_head(path)
    run_states = {"not_run_reason", "incomplete_reason"}
    assert run_states <= _columns(path, "source_run")
    command.downgrade(alembic_config(path), "0008")
    assert _tables(path) == TABLES - SEARCH
    assert not run_states & _columns(path, "source_run")


def test_down_to_0007_drops_the_tailored_resumes(tmp_path: Path) -> None:
    path = tmp_path / "auto_job.db"
    upgrade_to_head(path)
    command.downgrade(alembic_config(path), "0007")
    assert _tables(path) == TABLES - SEARCH - TAILORED


def test_down_to_0006_drops_the_llm_caches(tmp_path: Path) -> None:
    path = tmp_path / "auto_job.db"
    upgrade_to_head(path)
    command.downgrade(alembic_config(path), "0006")
    assert _tables(path) == TABLES - SEARCH - TAILORED - LLM_CACHES


def test_down_to_0005_drops_the_llm_tables(tmp_path: Path) -> None:
    path = tmp_path / "auto_job.db"
    upgrade_to_head(path)
    command.downgrade(alembic_config(path), "0005")
    assert _tables(path) == TABLES - SEARCH - TAILORED - LLM_CACHES - {"llm_call"}


def test_down_to_0004_drops_only_the_dashboard_columns(tmp_path: Path) -> None:
    path = tmp_path / "auto_job.db"
    upgrade_to_head(path)
    assert {"filters_json", "last_viewed_at"} <= _dashboard_columns(path)
    command.downgrade(alembic_config(path), "0004")
    assert _tables(path) == TABLES - SEARCH - TAILORED - LLM_CACHES - {"llm_call"}
    assert not {"filters_json", "last_viewed_at"} & _dashboard_columns(path)


def test_down_to_0003_drops_applications(tmp_path: Path) -> None:
    path = tmp_path / "auto_job.db"
    upgrade_to_head(path)
    command.downgrade(alembic_config(path), "0003")
    assert _tables(path) == TABLES - SEARCH - TAILORED - LLM_CACHES - {"application", "llm_call"}

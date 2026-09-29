"""Alembic's entry point: which database to migrate and what the schema should look like.

Run from codebase/backend:
    uv run alembic upgrade head          apply every migration
    uv run alembic downgrade -1          undo the last one
    uv run alembic revision --autogenerate --rev-id 0002 -m "..."   draft a new one
The CLIs also upgrade automatically on start (app/db.py), so users never need to.
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool
from sqlmodel import SQLModel

import app.models  # noqa: F401  (registers every table on SQLModel.metadata)
from app.config import load_config
from app.db import sqlite_url

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = SQLModel.metadata


def database_url() -> str:
    # Tests and app.db.upgrade_to_head set the URL; `alembic` on the command line uses config.yaml.
    return config.get_main_option("sqlalchemy.url") or sqlite_url(load_config().database_path)


def run_migrations_offline() -> None:
    """Print the SQL instead of running it (`alembic upgrade head --sql`)."""
    context.configure(
        url=database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # A plain engine on purpose, without app.db's foreign-keys listener. Batch mode changes a
    # SQLite table by copying it and dropping the old one; with foreign keys on, that drop
    # would fire ON DELETE CASCADE and silently empty dashboard_job.
    connectable = create_engine(database_url(), poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            # SQLite can't ALTER most things, so "batch mode" rebuilds the table instead:
            # create the new version, copy the rows, drop the old one, rename.
            render_as_batch=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

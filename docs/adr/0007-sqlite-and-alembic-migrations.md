# 0007. SQLite with Alembic migrations

Date: 2026-09-29
Status: Accepted

## Context
Stage 3 starts saving jobs and dashboards (spec FR-31). The app is single-user and local: one person per
install, on a laptop that is often off. Other people will clone the repo, so the schema must upgrade
itself on their machines as it changes in later stages, without anyone running database commands.

## Decision
- **SQLite**, one file at `database_path` from `config.yaml` (default `data/private/auto_job.db`,
  gitignored). Tables are SQLModel classes in `codebase/backend/app/models/`.
- **Alembic migrations** in `codebase/backend/migrations/`, with readable revision ids (`0001`, `0002`, …).
  The CLIs call `upgrade_to_head()` on start, so users never run Alembic themselves.
  - `render_as_batch=True`: SQLite can't `ALTER` most things, so batch mode rebuilds the table (create
    new, copy rows, drop old, rename).
  - A naming convention on the metadata gives every index and constraint a name, because batch mode can
    only drop or change a named constraint.
  - Migrations run with foreign keys **off**: batch mode's "drop old table" would otherwise fire
    `ON DELETE CASCADE` and empty `dashboard_job`.
  - Migrations use plain SQLAlchemy types (e.g. `sa.DateTime()`), not app classes, so they stay a frozen
    snapshot even if app code changes.
- **Private files:** a new database folder is created `0700` and the database file is always `0600`
  (readable only by you), since it will hold notes and application status. `.gitignore` covers `*.db`,
  `*.sqlite`, `*.sqlite3`, SQLite's side files (`-journal`, `-wal`, `-shm`) and backups.
- **Backup before migrating:** when an existing database is behind the latest migration, it is copied to
  `auto_job.db.bak-<revision>` (with SQLite's backup API) before the upgrade runs.
- **At runtime, foreign keys are on** (`PRAGMA foreign_keys=ON` on every connection). SQLite ignores them
  by default, which would make cascades silently do nothing.
- **Datetimes** are stored as UTC and read back timezone-aware, through a `UTCDateTime` column type that
  refuses naive values. SQLite has no timezone type.
- **Transactions:** one per board during a refresh, with no network call inside it. SQLite allows one
  writer at a time, so a transaction held open during a slow fetch would block every other writer.
- **No global session:** functions take a `Session` argument (dependency injection), so tests pass one on
  a throwaway database.
- **Tests** build each test database with `create_all` (fast). A migration test upgrades an empty file,
  checks that Alembic's `compare_metadata` finds no difference from the models, then downgrades to empty
  and upgrades again, so the shortcut can't drift from what users get.

## Alternatives considered
- **Postgres:** a server to install and keep running, with nothing gained for one user on one laptop.
- **`create_all` without migrations:** fine until the first schema change, which would break every
  existing user's database or force them to delete it.
- **JSON files:** no constraints to enforce "no duplicates", no queries, and no transactions.
- **One transaction per whole refresh:** all-or-nothing, but it holds the write lock for the entire run.
  Per board is enough, because saving is idempotent and re-running finishes the rest.

## Consequences
- One writer at a time. That's fine while only one refresh runs (FR-8a). The Stage 5 API will read during
  refreshes, so WAL mode (readers don't wait for the writer) is left for Stage 5.
- Every schema change needs a migration. `uv run alembic revision --autogenerate --rev-id 000N -m "..."`
  drafts one; review it before committing, and the drift test catches a forgotten one.

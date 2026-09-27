---
name: db-migration
description: Change auto-job's database schema safely with SQLModel + Alembic. Use when adding/changing tables, columns, indexes, or constraints.
---

# Database migration

1. Explain the change and why (a migration is a versioned, reversible change to the database structure).
2. Update the SQLModel model in `codebase/backend/app/models/`. Update the data model table in `spec.md` §5.
3. Generate: `cd codebase/backend && uv run alembic revision --autogenerate -m "short description"`.
4. **Read the generated file** — autogenerate misses things (renames look like drop + add, which loses
   data; SQLite needs `batch_alter_table` for many column changes; server defaults for new non-null columns).
   Fix it by hand if needed.
5. Apply and reverse: `uv run alembic upgrade head`, `uv run alembic downgrade -1`, `uv run alembic upgrade head`.
   All three must succeed.
6. Add indexes for columns used in filters/sorting (e.g. score, status, posted_at, canonical_key).
7. Run the test suite. Existing user data must survive the migration — others will upgrade their own local
   databases.

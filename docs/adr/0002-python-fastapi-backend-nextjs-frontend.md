# 0002. Python (FastAPI) backend and Next.js frontend

Date: 2026-09-27
Status: Accepted

## Context
The backend fetches job feeds, stores them, computes embeddings, calls a local LLM, and renders DOCX/PDF
files. The frontend is a set of interactive dashboards. It must run locally on a Mac, be free, and be easy
for others to set up. The author also wants to learn a realistic full-stack architecture.

## Decision
- Backend: Python 3.12+, FastAPI, SQLModel, Alembic, SQLite, dependencies managed by `uv`, in `codebase/backend/`.
- Frontend: Next.js (App Router), TypeScript, Tailwind, in `codebase/frontend/`.
- They talk only over HTTP/JSON. Frontend API types are generated from FastAPI's OpenAPI schema
  (`openapi-typescript`), never hand-written.
- SQLite is the database: one file, no server, enough for one user.

## Alternatives considered
- Python only (server-rendered templates or Streamlit) — simpler, but weaker for a polished interactive
  dashboard and teaches less about API boundaries.
- Node/TypeScript only — one language, but Python's ecosystem for LLMs, embeddings, and document
  generation is stronger.
- PostgreSQL — more powerful, but needs a running server; overkill for one local user.

## Consequences
Two toolchains (uv and npm) to install and keep up to date. The HTTP boundary keeps the two sides
independent and testable, and the generated types keep them in sync. If multi-user hosting is ever needed,
SQLite would be the first thing to revisit.

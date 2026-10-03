# 0013. REST API: contract, injection and the jobs query

Date: 2026-10-03
Status: Accepted

## Context
Stage 5 puts an HTTP API (spec §6) between the database and the Next.js dashboard. The frontend never
touches the database (ADR 0002), and its types are generated from the OpenAPI schema. The jobs list must
answer in under 300 ms with 5k jobs, and tests must not need the network or Ollama.

## Decision
- **Response models only.** Routers return Pydantic models in `app/api/schemas.py`, never SQLModel rows.
  The contract can then change independently of the tables, the list leaves out `description`, and
  `/docs` and the generated TypeScript describe exactly what is sent.
- **One query per page.** `GET /jobs` filters, sorts and paginates in SQL (`LIMIT/OFFSET`) over job joined
  to score and application. A second query fetches the sources of that page's jobs. Jobs with no date or
  score sort last in both directions, with the id as a tie-breaker so pages don't shuffle. `sort` is
  validated against a list, so a client never chooses a column name.
- **Status lives in an `application` table**, one row per job, created on the first change. A job with no
  row is "new". Filtering by `new` therefore includes jobs with no row.
- **Dependency injection.** Routers take `SessionDep`, and the slow or external parts (`get_refresher`,
  `get_scorer`) are dependencies too. Tests override them with fakes.
- **Errors** are `{"detail": ...}`: 404 unknown id, 409 duplicate dashboard name, 422 invalid input,
  503 unreadable config on refresh.
- **Refresh is synchronous.** `POST /dashboards/{id}/refresh` answers when it finishes (tens of seconds).
  It is one user on one machine, so a job queue would be machinery for nothing yet.
- **Manual add** stores source `manual` with an id derived from the URL (same URL twice = one job) and joins
  an existing job when the canonical key matches (ADR 0008). The URL is never fetched.
- **Local-API hardening** (security review): CORS stops a page *reading* a response, not *sending* a
  request, so the app also refuses other `Host` names (DNS rebinding) and state-changing requests whose
  `Origin` isn't the frontend. Requests with no `Origin` (curl, scripts) are allowed. Only one refresh runs
  at a time (a second gets 409), a scoring pass that finds another running skips itself, list inputs have size limits, and error
  messages that contain file paths or resume values go to the log, not the response. Run the server on
  127.0.0.1 (the `fastapi dev` default).
- **Manual import** never rewrites an existing job's details; it only attaches its link, and a
  simultaneous import of the same URL is retried instead of failing.
- **CORS** allows only `http://localhost:3000` and `127.0.0.1:3000`, with the methods the API uses.

## Alternatives considered
- Returning ORM objects: leaks columns and ties the frontend to the schema.
- Cursor pagination: better for huge or changing lists; page numbers are what the table UI needs and 5k rows
  is small.
- A background task/queue for refresh, with polling: right once refreshes outgrow a request (Stage 10).
- A status column on `job`: would sit beside source-owned fields, while status is the user's own data.

## Consequences
- Pagination is by offset, so a refresh between two page loads can shift rows. Acceptable here.
- Text search uses `LIKE` over title, company, location and description. It's fast at this size; SQLite FTS
  is the upgrade if the pool grows by 10x.
- Source-run errors are returned as stored. When Stage 9b adds keyed APIs, scrub keys from error text before
  saving a `SourceRun`.
- Not built yet, by the stage plan: tailoring, autofill and resume endpoints (Stages 8, 8.5),
  `/ingest/run` and `/scores/recompute` (CLIs cover them until Stage 10).

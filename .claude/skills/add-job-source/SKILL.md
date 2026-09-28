---
name: add-job-source
description: Add a new job source adapter to auto-job (e.g. a new job board, ATS platform, or API). Use when the user wants to pull jobs from a new site or service.
---

# Add a job source

1. **Check first:** the source must have a public API or feed. Don't scrape HTML. Never add LinkedIn,
   Handshake, Indeed, Glassdoor, or anything that needs a login or forbids automated access. Read its
   terms (rate limits, attribution, API key) and note restrictions in the CLAUDE.md sources table. Never
   use login credentials or bypass CAPTCHAs/bot protection.
2. **Classify it** (spec FR-4): company ATS board, search API, remote-job feed, or community list. This
   decides how a dashboard's keywords are applied: sent in the query (search APIs) or filtered locally
   after fetching (everything else).
3. **Capture fixtures:** save a real response to `codebase/backend/tests/sources/fixtures/<source>.json`,
   trimmed to a few jobs that cover the source's quirks (strip any personal data), and add a row to
   `tests/sources/fixtures/README.md` saying where it came from.
4. **Adapter:** create `codebase/backend/app/sources/<source>.py` implementing the `JobSource` protocol:
   `fetch(query) -> list[RawJob]` and `normalize(raw) -> Job`. Always set `source`, `external_id`, and the
   original listing `url`. Read the payload through a small private Pydantic model listing only the fields
   you use (see `greenhouse.py`). Keep `normalize()` pure (no I/O). Use the shared helpers:
   `html_to_text`, `join_locations`, `mentions_remote` (`app/sources/text.py`) and `classify_job_type`
   (`app/sources/job_type.py`); keep salaries only when yearly. `Job` itself strips control characters and
   rejects non-http(s) URLs. For semi-structured sources (HN comments, SimplifyJobs lists), parse tolerantly
   and log rows that can't be parsed rather than failing.
5. **Network hygiene:** make every request through the shared `PoliteHttp.get_json` (`app/sources/http.py`):
   timeouts, retries with backoff, 1 request/s per host, descriptive User-Agent. Pass API keys via `params=`,
   never in the URL string. Raise `SourceError` for an unexpected response shape; the runner
   (`app/ingest/run.py`) records it on that board's result (the SourceRun log from Stage 3) — one broken
   source must never stop the others.
6. **Config:** register the adapter in `build_sources()` (`app/ingest/run.py`). For a company ATS, add a
   field to `CompanyBoards` (`app/config.py`) and verified boards to `data/companies.yaml`; other settings go
   in `config.yaml` / `config.example.yaml` — nothing hardcoded. API keys go in `.env` / `.env.example`; if a key is missing,
   the source is skipped with a clear message, not an error.
7. **Tests:** `normalize()` against the fixtures (title, company, location, remote, posted date, URL,
   description), a test that a fetch failure is recorded, not raised, and a test that a missing key skips
   the source. No live HTTP.
8. **Dedupe check:** confirm the same job from this source and another merges into one canonical Job, and
   that refreshing a dashboard twice adds it to that dashboard only once.
9. Update the sources table in `CLAUDE.md` and the source list in `spec.md` (FR-4).

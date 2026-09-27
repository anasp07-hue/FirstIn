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
3. **Capture fixtures:** save one or two real responses to `codebase/backend/tests/fixtures/<source>/` (strip any
   personal data).
4. **Adapter:** create `codebase/backend/app/sources/<source>.py` implementing the `JobSource` protocol:
   `fetch(query) -> list[RawJob]` and `normalize(raw) -> Job`. Always set `source`, `external_id`, and the
   original listing `url`. For semi-structured sources (HN comments, SimplifyJobs lists), parse tolerantly
   and log rows that can't be parsed rather than failing.
5. **Network hygiene:** shared httpx client with timeouts, retries with exponential backoff, a per-source
   rate limit, and a descriptive User-Agent. Errors are caught and recorded in the SourceRun — one broken
   source must never stop the others.
6. **Config:** register the source and its settings (enabled, companies) in `config.yaml` /
   `config.example.yaml` — nothing hardcoded. API keys go in `.env` / `.env.example`; if a key is missing,
   the source is skipped with a clear message, not an error.
7. **Tests:** `normalize()` against the fixtures (title, company, location, remote, posted date, URL,
   description), a test that a fetch failure is recorded, not raised, and a test that a missing key skips
   the source. No live HTTP.
8. **Dedupe check:** confirm the same job from this source and another merges into one canonical Job, and
   that refreshing a dashboard twice adds it to that dashboard only once.
9. Update the sources table in `CLAUDE.md` and the source list in `spec.md` (FR-4).

# 0009. Dashboards as saved keyword searches

Date: 2026-09-29
Status: Accepted

## Context
Spec FR-5a: a dashboard is a saved keyword search with one or more comma-separated keywords and an
"Include similar listings" toggle (on by default). A job can match several dashboards and must still be one
job with one score, status and set of notes.

## Decision
- **`dashboard`** stores the name (unique), the keywords exactly as entered after dropping blanks and
  repeats (a JSON list), `include_similar`, and `last_refreshed_at`.
- **Keywords are expanded at refresh time**, not when saved. With `include_similar` on, each keyword also
  matches the terms grouped with it in `keyword_groups`; off (`--exact`), only the keywords as typed.
  Editing the keyword groups therefore affects every dashboard at its next refresh.
- **`dashboard_job`** is a join table with primary key `(dashboard_id, job_id)`. That key makes "a job
  appears at most once per dashboard" a database rule, and lets one job belong to many dashboards.
  Rows are added with `INSERT … ON CONFLICT DO NOTHING`.
- **Deleting a dashboard** cascades to its `dashboard_job` rows only. Jobs stay, and `source_run` rows
  keep their history with `dashboard_id` set to NULL.
- **Membership only grows.** A job is never removed from a dashboard because it stops matching (for
  example, after switching to `--exact`). Closed jobs stay visible as closed.
- **`last_refreshed_at`** is set only when at least one board was fetched successfully, so Stage 10's
  refresh-on-start treats a fully failed refresh as not done.
- Per-dashboard filter overrides (`filters_json`) and `last_viewed_at` wait until something uses them
  (Stages 5–6).

## Alternatives considered
- **A `dashboard_keyword` table:** only useful for "which dashboards use keyword X", which nothing needs.
- **Storing the expanded keywords:** freezes the groups at creation time and hides from the user which
  terms they actually typed.
- **A `dashboard_id` column on `job`:** a job could then belong to only one dashboard, which breaks
  shared status and notes (FR-6).
- **Recomputing membership on every refresh** (removing jobs that no longer match): surprising for the
  user, and it would drop jobs they may be tracking.

## Consequences
- Refreshing N dashboards fetches every board N times. Stage 10's "refresh all" can fetch once and apply
  each dashboard's filter, because fetching (`process_board`) and saving (`save_board`) are already
  separate steps.
- A refresh also updates the details of any stored job that appears in a board's listing, even one that
  doesn't match this dashboard, so every job stays fresh.

# 0030. Source health per source, and the manual-add form

Date: 2026-11-05
Status: Accepted

## Context
Stage 9e finishes Stage 9 with two dashboard pieces: a manual-add form (FR-4a) and per-source health.

- **Manual add** already had an API, `POST /jobs/import` (Stage 5, ADR 0013). It stores a pasted listing
  as source `manual`, with an id made from the URL, and attaches it to a board job with the same
  canonical key. It never fetches the URL. Only the form was missing.
- **Source health** in `/stats` was one row per (source, board): `healthy` (no error), the last run and
  the last error. Two problems:
  - `data/companies.yaml` grew to 2,074 boards in 9a, so the table had over 2,000 rows, almost all of
    them "Healthy".
  - `healthy = error is None`, so a source that didn't run on purpose (no key, budget spent, turned
    off, list not searched; 9b–9d) showed as healthy. A search that stopped partway also showed as
    healthy. The refresh toast said nothing about either.

## Decision
- **`/stats` returns `sources`, a summary per source:** boards, ok, failed, not run, incomplete and
  the last run. It also returns `problems`: every board whose newest run isn't ok, with its `state`
  (`failed` | `not_run` | `incomplete`) and reason. `SourceHealth` and `healthy` are gone; the
  frontend types are regenerated.
  - A run's state comes from its `SourceRun` fields, a failure taking precedence (`run_state` in
    `app/api/stats.py`). Sources with a failure are listed first.
  - Search sources run once per dashboard, so a board's state is the **worst of each dashboard's
    newest run** of it (`board_states`). One dashboard's later success doesn't hide another's
    failure; the board stays failed until that dashboard runs it again.
- **The stats page** (`components/source-health.tsx`) shows the per-source table and, under "Boards to
  look at", one `<details>` per source listing its problem boards. A source with a few failures is
  open; one with only "not run" boards, or with very many problems, starts closed.
  - "Not run" is shown in a neutral colour, "Stopped early" in amber and "Failed" in red.
  - The "Boards failing" figure counts failures only.
- **The refresh toast** adds "N not run" and "N stopped early" to its title, and counts failures out
  of the boards that ran. Its details get one line per source and reason for not-run boards, and
  one per board for searches that stopped early.
- **The "Add job" button** is on every jobs list (a dashboard or All jobs). It opens a wide dialog:
  - Fields: URL, title, company, optional location, remote (yes / no / not stated), the pasted
    description, and a dashboard (the current one by default, or none).
  - It posts to `/jobs/import`, then opens the job page with a toast. A URL already saved opens the
    existing job and says the pasted text wasn't stored again.
  - The API's validation messages show in the form.
  - `JobImportOut.attached` says when the paste matched a job already stored from another source.
    The toast then says that job's own description was kept and the manual link was added to it.

## Alternatives considered
- **Keep one row per board, paginated or filtered on the page.** Every row would be "Healthy" apart from
  a handful, so the reader has to search for the few that matter. It also sends ~2,000 rows on every
  `/stats` call, and `/stats` is also used for the jobs toolbar's source list.
- **Group in the frontend from the per-board list.** It's the same data, but the API would keep sending
  the 2,000 rows. The server already knows the states, so the summary belongs in the response.
- **Keep `healthy` and add `state` beside it.** Two fields that could disagree. Nothing outside this
  repo reads the API (one install, one user), so the contract changed in place.
- **Fetch the URL to pre-fill the form.** FR-4a rules it out: no scraping, and the pasted text is what the
  user saw.

## Consequences
- With every board healthy, the stats page shows about 15 rows and "Every board's last run worked."
  When a host goes down, its source summary shows the count at once; the problem list for that source
  starts closed if it's long.
- A board removed from `companies.yaml` keeps its last run in `source_run`, so it's still counted until
  Stage 10's retention prunes old runs.
- Manual jobs (source `manual`) have no runs, so they're not in source health or the jobs toolbar's
  source filter (unchanged).
- The two polish items this closes (manual-add form; "not run" shown as healthy) are removed from the list.

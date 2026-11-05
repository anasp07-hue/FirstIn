# 0026. Search-API sources: since-dates, call budgets, close by age, link ranking

Date: 2026-11-03
Status: Accepted (amends 0008 for search sources, and 0006's HTTP layer)

## Context
Stage 9b adds Adzuna, Jooble and The Muse. Unlike company boards, they return a *slice* of jobs for a
query, not a company's full listing, so FR-7 (a) ("missing from the listing = closed") can't apply. Their
free keys have small quotas: Adzuna allows 25 calls a minute and 250 a day, and Jooble's key allows 500
calls in its whole lifetime. Jooble puts the key in the URL path, and our error messages name URLs. Adzuna
and Jooble send only a ~500-character snippet. The Muse has no keyword parameter, and live checks showed
neither of its sort orders is by date.

## Decision
- **Fixed board per source** (`adzuna:us`, `jooble:all`, `muse:all`), `full_listing = False`. All three
  are always built; one turned off in config, without its key or (The Muse) without categories is
  "not run", and its stored jobs still close by age.
- **Close by age** (FR-7 b): in `save_board`, a search link closes once its job's posting date (or
  first-seen date) is older than `search.max_age_days`. A too-old job is never reopened. A company-board link
  for the same job keeps it open, because a job closes only when all its links have.
- **Since-date per dashboard and source** (`search_watermark`, migration 0009). A search sends the start of
  the last *complete, saved* search, minus `sources.search_overlap_days` (2). A fingerprint of the
  keywords the source sends (the first `max_keywords`), exclude words, search filters and the source's own
  settings (incl. `max_pages`) is stored with it; when it changes,
  the full `max_age_days` window is searched again. The watermark only moves in the same transaction that
  saves the jobs. Adzuna sends it as `max_days_old`. Jooble (no date filter) and The Muse (not sorted by
  date) ignore it, and the local filters drop old jobs.
- **Call budgets**: PoliteHttp calls `budget.spend()` before every attempt, retries included. Counts live
  in `source_call_count` (source, UTC day), added with an atomic `ON CONFLICT DO UPDATE` and committed
  right after the fetch. The defaults are Adzuna 200 a day, and Jooble 5 a day with 450 for its lifetime.
  `BudgetSpent` is a `SourceSkipped`, never a `SourceError`, which adapters swallow per item.
- **One query per keyword**, your typed keywords first, capped per source (`max_keywords`). A search for
  internships only adds "intern" to each query (`server_query`): the first real refresh found 0 matches
  without it, because "software engineer" alone returns the newest full-time jobs. The fingerprint has a
  version, bumped when adapters change what they send, so since-dates start over.
- **Partial results**: a search that stops after at least one good request raises `FetchIncomplete`. Its
  jobs are saved, but the since-date doesn't move. For a full-listing source, the same exception is an error.
- **Run states**: `SourceRun.not_run_reason` (no key, budget spent, nothing configured, dry run) and
  `incomplete_reason`, next to `error`. Dry runs never spend a budget.
- **Link ranking** (`LINK_RANK`): company boards (0) > The Muse (1) > Adzuna and Jooble (2), so a snippet
  never owns a job's details (not even when it reposts a closed board job: the job reopens, the text
  stays). The dashboard's link prefers an *open* listing first, then rank, since a closed page is gone.
- **Page caps**: Adzuna is newest first, so hitting `max_pages` keeps the newest and still counts as
  complete (searching again couldn't reach the rest); it's logged. The Muse's capped read is incomplete.
- **Secrets**: PoliteHttp gets the key values and replaces them (raw and URL-encoded) with `***` in
  every error it raises, raised `from None` so no chained httpx error repeats the URL. The run log is
  scrubbed again, and the `httpx` logger is set to WARNING.
- **Attribution**: Adzuna's terms ask for "Adzuna" (≥116×23 px, linked) on every advert shown, so the
  dashboard shows "Jobs by Adzuna". The Muse's link-back is the listing link itself.
- USAJOBS isn't built (the user skipped its key; federal jobs rarely fit).

## Alternatives considered
- Adzuna `what_or` (1 call for all keywords): it ORs single words, so the pages fill with any "engineer".
- Keeping the since-date or the call counts in `SourceRun`: neither can express "the keywords changed",
  dry runs write no `SourceRun`, and Stage 9a2 will share one fetch across dashboards.
- "The longer description wins": two full sources whose lengths change would trade ownership.
- Never putting URLs in messages: depends on every adapter and library following a rule, so it fails open.
- A single `status` column on `SourceRun`: it would change what `error IS NULL` means to existing queries.

## Consequences
- Snippet-only jobs score weaker and noisier (few skills found, requirements "unknown") until a board link
  takes over and they're rescored.
- Search locations don't name the country ("Redmond, WA"), so Adzuna's is built from its `area` and Jooble's
  key country is added. Those strings rarely equal a board's, so cross-source merges are rare. That's harmless
  (ADR 0008) but a polish item: US state recognition in dedupe and filters.
- A budget-limited search covers the same window again on its next run. Adzuna refreshes are slower
  (2.5 s per call). With `max_age_days: null`, search links never close.
- The Muse reads every page up to `max_pages` (about 44 for software-engineering internships) on each
  refresh, because it can't stop at a date.
- `save_board` loads all of a search source's links. Stage 10 retention keeps that bounded.

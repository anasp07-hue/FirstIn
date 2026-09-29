# 0006. Job source adapters, shared HTTP policy, and local filtering

Date: 2026-09-28
Status: Accepted (`Job` was renamed `Listing` and `--no-expand` became `--exact` in Stage 3; see ADRs 0008 and 0009)

## Context
Stage 2 adds the first job sources: Greenhouse, Lever and Ashby. None has a search API, so every job for
each configured company is fetched and filtered locally. Each API has its own shape and quirks (escaped
HTML, epoch-millisecond dates, an `isRemote` flag that is true for hybrid jobs, hourly and monthly pay),
and one broken company must not break a run. Many more sources follow, other people will run the app with
their own company lists, and the user wants coverage of as many companies as possible.

## Decision
- **Adapters.** Every source implements `JobSource`: `fetch(query) -> list[RawJob]` does the I/O, and
  `normalize(RawJob) -> Job` is a pure translation into one shared Pydantic `Job`. There is one adapter
  instance per (source, company board). Adapters read payloads through private models that list only the
  fields they use and ignore unknown ones, because we don't control these APIs.
- **Job shape.** Dates are UTC; descriptions are plain text (the HTML stays in `RawJob.payload`); `remote`
  is tri-state (`None` = the source doesn't say); salaries are kept only when yearly, with
  `salary_currency` (added to spec §5).
- **HTTP.** All requests go through `PoliteHttp`: explicit timeouts, up to 3 attempts with exponential
  backoff and jitter on transport errors, 429 and 5xx (honouring `Retry-After`, capped at 30 s), no retry
  on other 4xx, one request per second per host, and a User-Agent naming the project, never the user.
- **Filtering.** Keywords (whole words, title only; a job matches any of them) and the `search`
  defaults (locations as whole words, remote include/only/exclude, max age, exclude words) are pure
  functions applied after normalization, shared by every source.
- **Keyword groups (query expansion).** Exact phrases miss synonyms ("software engineer" vs "Software
  Developer"), so each keyword is expanded with its group from `data/keyword_groups.yaml` (shared starter
  set of true synonyms) plus `keyword_groups` in `config.yaml`. Expansion is one step (groups don't chain)
  and the CLI prints the expanded list, so every match is explainable. `--no-expand` turns it off.
- **Job type.** `employment_type` is one of full-time / part-time / internship / contract, worked out by
  rules: an intern/co-op or part-time title wins, then the source's own field ("Permanent", "FullTime",
  "Fixed-Term", ...), else `None` (undecided). `search.job_types` (or `--job-type`) filters by it; undecided
  jobs count as full-time, since a job mentioning none of these almost always is. Stage 7 will ask the
  local LLM about undecided jobs only.
- **Error isolation.** The runner catches failures per board (recorded on `BoardResult`) and per job
  (counted as skipped).
- **Company lists.** A starter list of verified boards ships in `data/companies.yaml` (public facts, not
  personal data); `config.yaml` adds the user's own as `token: display name` pairs.
- **Deferred.** The raw-response session cache (FR-29/30) waits for Stage 10, where sessions exist; it
  will go inside `PoliteHttp.get_json`. Fetching stays sequential until a large company list shows it's
  too slow (20 boards, about 4,400 jobs, took 26 s).

## Alternatives considered
- One adapter per source looping over its companies — error isolation would be repeated in every adapter.
- Filtering inside adapters — the same rules duplicated per source.
- Matching keywords in descriptions too — floods results; relevance is the match score's job (Stage 4).
- Stemming or any-order word matching — catches "engineering" but not "developer", and adds noise.
- Undecided job types always kept, or always dropped, when filtering — kept floods an internship search with
  every Greenhouse job; dropped removes nearly all Greenhouse jobs from a full-time search.
- Contract detection from titles — "Contracts Manager" is a full-time job.
- Embedding similarity to decide which jobs are kept — catches unlisted synonyms but is fuzzy, needs Ollama,
  and is slow over thousands of jobs; embeddings arrive in Stage 4 for ranking instead.
- `tenacity` for retries, `rich` for tables — good libraries, but not needed at this size.
- Concurrent fetching — faster, but harder to keep polite and to debug; revisit when the list grows.
- Company list only in `config.yaml` — every new install would start almost empty.

## Consequences
A new source is one file plus fixtures, and tests need no network. Greenhouse falls back to `updated_at`
when `first_published` is missing, so its dates can look newer than they are. FAANG companies don't use
these three ATSs, so their jobs only arrive with the search APIs (Stage 9). Stage 3 maps `Job` onto tables
and turns `BoardResult` into the `SourceRun` log.

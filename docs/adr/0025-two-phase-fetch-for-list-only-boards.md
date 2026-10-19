# 0025. Two-phase fetch for boards that list summaries only

Date: 2026-10-19
Status: Accepted

## Context
Stage 9a adds SmartRecruiters and Workable company boards. Workable's widget API returns every job with
its description in one request, like Lever. SmartRecruiters doesn't: its public Posting API pages
through short summaries (id, title, location, date, type; 100 per request) with no description and no
link, and each posting's full text needs its own request. ServiceNow lists 703 postings. At our polite
1 request per second per host, fetching all of them would take about 12 minutes per refresh, and
refreshes run one at a time.

Two existing rules make the shortcut delicate:
- Closing (ADR 0008) compares stored links with the board's *full* listing. A board that returned only
  the jobs matching one dashboard would close every other dashboard's jobs from that company.
- `save_board` updates every stored job it sees in a listing, matched or not. A summary normalized with
  an empty description would be a wrong update (today `changed_fields` happens to keep a known
  description, but nothing should depend on that).

## Decision
`SmartRecruitersSource.fetch()` works in two phases (`app/sources/smartrecruiters.py`):
1. **Page through every summary.** Their ids are the full listing, so `full_listing` stays True and
   closing works as before. Paging by offset can skip or repeat a posting added or removed mid-way, so
   the distinct ids must equal the API's `totalFound`, or the fetch fails (nothing closes; the next
   refresh retries). More than 10,000 postings also fails, to bound the loop.
2. **Fetch in full only the postings whose title passes the search's two title checks**: a keyword
   (`has_keyword`) and no excluded word (`excluded_word`, from the new `SearchQuery.exclude_keywords`).
   `reject_reason` calls the same two functions (in `app/sources/text.py`, so an adapter can use them
   without importing `app.ingest`), so nothing the filters would keep is skipped; a test checks that.
   Newest first, at most `sources.smartrecruiters_max_details` (config, default 100) per board and
   refresh; past it, a warning is logged. Location, age and job type aren't pre-checked: they'd mean
   normalizing summaries in a second way.

Every summary comes back as a `RawJob`. The ones not fetched in full have the new **`RawJob.listed_only`**
flag: `process_board` reads their id into `seen_ids` (so they count as listed and aren't closed), counts
them in `BoardResult.listed_only`, and goes no further: never normalized, stored, or updated.

A detail request that fails (often a 404 because the posting closed between the two phases), or that
returns a different id, leaves the bare summary as the payload. `normalize()` can't read a summary, so
the job is counted as **skipped**, which the run log already stores; its id was still read, so it
stays open. Even if every detail request fails, the board doesn't fail: closing needs only the
summaries, and one posting closing between the two phases mustn't block a whole company's closing.
No database change was needed.

Detail URLs contain the posting id, so ids that aren't plain (`[A-Za-z0-9_-]+`) are never fetched.

## Alternatives considered
- **SmartRecruiters' own `q=` search with `full_listing=False`.** One request, but its jobs could
  never close (`can_close` only trusts full listings), and the server matches by its own rules, not our
  whole-word title match.
- **A new `JobSource` method or a `FetchResult` return type** carrying the full id list separately.
  Cleaner on paper, but it changes the protocol and every adapter to serve one source.
- **Fetch every detail.** Simple and complete, but minutes per refresh for one company.
- **Hide it in `changed_fields`** ("ignore an empty description"). A rule nobody can see, and it would
  still store summaries for jobs nobody searched for.

## Consequences
- A refresh costs `ceil(postings / 100)` requests plus one per matching title (8 + a few for ServiceNow).
- A stored SmartRecruiters job whose title doesn't match the dashboard being refreshed isn't updated in
  that refresh; it is when a dashboard it matches refreshes.
- A broad keyword on a big company can hit the cap (a live "software engineer" search on ServiceNow did,
  before excluded words were pre-checked). The oldest extra matches are listed by id only, logged, and
  shown as "id only N" in the CLI; raise the cap in `config.yaml` if needed. The API and run log don't
  show that count yet (9e, per-source health).
- Details are fetched again on every refresh. If that gets slow, the next step is the session-only raw
  cache the spec describes (Stage 10), not a change here.
- An unknown SmartRecruiters company id returns 200 with no postings, not an error. `can_close`
  already refuses to close on an empty board, and a warning names the id.
- Workable's widget API is undocumented and may change without notice; the adapter fails loudly
  (`SourceError`) on an unexpected shape, and one request per board keeps it polite.

# 0027. Refresh at scale: one pass per board, a session cache, one worker per host

Date: 2026-11-04
Status: Accepted (amends 0006's HTTP layer)

## Context
The company list grew to about 2,075 boards (Greenhouse 751, Ashby 609, Lever 286, SmartRecruiters 251,
Workable 177). A refresh fetched every board one after another at 1 request/s. One dashboard took about
90 minutes, and each extra dashboard fetched every board again. Keyword filtering is local (FR-4), so the
same board was downloaded once per dashboard. SQLite allows one writer. Search APIs have per-dashboard
since-dates and shared call budgets (ADR 0026).

## Decision
- **One pass for many dashboards.** `refresh_dashboards(ids)` (app/ingest/refresh.py):
  - It fetches each company board once with the union of the dashboards' keywords. Only SmartRecruiters
    uses those keywords, to pick which job details to fetch. Its `max_details` cap applies to each
    dashboard's keywords separately (`SearchQuery.keyword_sets`), so one dashboard's titles never use up
    another's.
  - It normalizes the board once (`read_board`), then filters and saves it per dashboard (`filter_board`,
    `save_board`).
  - `refresh_dashboard` is the one-dashboard case. The CLI's `--all` refreshes every dashboard.
  - Saving is idempotent, so the second dashboard's save only adds its own matches. The board-level counts
    (updated, closed) appear in the first dashboard's run log. There's one `SourceRun` per dashboard and
    board, as before.
  - Company boards are saved before search APIs, so a search-API snippet merges into a board's job rather
    than the other way round.
- **Session cache** (`app/ingest/board_cache.py`, FR-29):
  - After a complete fetch, the board's raw job objects are written gzip-compressed to
    `data/cache/boards/<source>/`. That's the `RawJob` list with each API's payload untouched. The write is
    atomic: a temp file, then `os.replace`.
  - A board fetched less than `sources.board_reuse_minutes` (default 60) ago is read from the cache.
    Freshness is the stored fetch time, not the file's mtime. 0 turns the cache off.
  - A source whose fetch depends on the query (`PrefilteredSource`, so SmartRecruiters) reuses an entry
    only if it `covers` the query, meaning no title the query wants was left listed-only.
  - Failed, incomplete, not-run and empty fetches are never cached, and neither are search APIs. An empty
    listing could be an API glitch, and caching it would hide the board for an hour. A corrupt,
    mismatched or oddly shaped file is a miss and gets deleted: loading never raises.
  - Stage 10 calls `clear()` at startup (FR-30).
  - A full listing read from the cache is still a full listing, so closing follows FR-7 unchanged.
- **One worker thread per source, which is one per API host** (`app/ingest/fetch_pass.py`):
  - Workers fetch (or read the cache) and normalize. They hand each board to the main thread through a
    bounded queue (50 boards). That's backpressure: when the main thread is slow, the workers wait.
  - The main thread alone classifies job types with the LLM, writes the database, and runs the search APIs
    after the board pass, with ADR 0026's budgets and since-dates unchanged.
  - PoliteHttp books each host's next request slot under a lock and sleeps outside it. So 1 request/s per
    host holds whatever the number of threads.
- **Failures stay contained.** A worker that crashes fails only its host's remaining boards. A host that
  fails 10 boards in a row with timeouts, 429s or 5xx errors (`SourceError.transient`) is treated as down
  (a circuit breaker) and its remaining boards fail at once, unless the cache has them fresh. 404s
  don't count. Nothing closes for a failed
  board.
- **Threads, not asyncio.**

## Alternatives considered
- **Fetch per dashboard (as before), only in parallel.** Simple, but N dashboards still cost N times the
  requests. A "Refresh" right after a start-up refresh would fetch everything again.
- **An HTTP-level (per URL) cache.** It matches FR-29's "raw responses" literally, but:
  - a board's pages would be cached separately, so a half-failed board could mix two moments in time
    (SmartRecruiters checks `totalFound` across pages);
  - search URLs carry keys and since-dates;
  - freshness belongs to a board, not to a URL.
  FR-29 now says "each board's raw job objects".
- **asyncio + httpx.AsyncClient.** It scales to thousands of connections, which polite 1 request/s per
  host never needs. It would mean rewriting every adapter, PoliteHttp's retries and every test fake. The
  work waits on the network, where the GIL is released, so threads aren't held back.
- **Database writes from the workers.** SQLite has one writer; busy waits and lock errors would replace a
  simple queue.
- **Search APIs on their own worker.** That saves about 90 s per dashboard, but budgets would be loaded and
  spent across threads. They stay in the main thread until that time matters.
- **A `cached` column on SourceRun.** Deferred to 9e (source health). Meanwhile the CLI shows "cached".
- **Restructuring `save_board` into "save the board once" + "attach per dashboard".** Cleaner on paper,
  but it rewrites the tested owner and closing code with no change in behaviour. Calling it N times costs
  a few extra link loads per board.

## Consequences
- A full refresh takes about as long as its biggest host (Greenhouse, roughly 13–15 min), plus the search
  APIs (~90 s per dashboard). Before, it was the sum of all hosts, per dashboard.
- A refresh soon after another makes no board requests; its jobs can be up to an hour old.
- Board results arrive in completion order. Reports are sorted back into config order, and which of two
  boards on different hosts stores a shared job first depends on timing. Ownership still follows
  `LINK_RANK`, then the earliest link.
- When the main thread stalls (LLM job types on a first refresh), the bounded queue makes the workers
  wait. Memory stays bounded and the refresh just takes longer.
- A host whose responses take longer than 1 s is limited by latency, not by the rate limit. Slot booking
  would allow a second worker per host without breaking 1 request/s, if measurements show it's needed.
- The run log can't tell a cached read from a fresh fetch yet (9e).

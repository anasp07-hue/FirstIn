# 0008. Dedupe key and when jobs close

Date: 2026-09-29
Status: Accepted

## Context
Spec FR-6 says the database never holds two copies of a job, and FR-7 says jobs close only on evidence
from successful fetches, never because time passed (the laptop is often off). The same real job can be
listed on several boards (Greenhouse and Lever for one company). Also, a dashboard stores only the jobs
that match its keywords, while each company board returns every open job.

## Decision
**Matching a listing to a stored job**, in order:
1. The same `(source, external_id)` as a stored link is always the same job (unique in `job_source_link`).
2. Otherwise, a job with the same **canonical key** gets a new link. `canonical_key` is unique in `job`,
   so the database itself guarantees one row per real job.
3. Otherwise, a new job is stored.

**The canonical key** is `company|title|location`, each normalized conservatively
(`app/ingest/dedupe.py`):
- all parts: Unicode NFKC, case-folded, `&` → "and", punctuation except `+` and `#` removed, spaces collapsed;
- company: trailing legal suffixes dropped (`Inc`, `LLC`, `Ltd`, `Corp`, `Co`, `PLC`, `GmbH`, `PBC`, …);
- title: only `Sr` → senior and `Jr` → junior. Level markers ("II", "Staff") are kept;
- location: split on `/ ; |`, words sorted within each location, then locations sorted and deduplicated,
  so "Remote (US)" = "US Remote" and "London / Stockholm" = "Stockholm / London". Country names are not
  guessed ("US" ≠ "USA").

The key is fixed when a job is first stored. Later lookups find the job by `(source, external_id)` first,
so an edited title does no harm.

**Updating a job seen again:** a job listed on several sources has one *owner*, its earliest link that
is still open. Only the owner's listing overwrites the job's details; other sources only fill empty fields.
Without this, two sources wording a job differently ("Remote (US)" vs "US Remote") would overwrite each
other on every refresh. An empty value (`None` or `""`) never overwrites a known one, and `posted_at` only
moves earlier. A re-seen job with nothing changed counts as neither new nor updated, which makes a second
refresh report `new=0 updated=0` (idempotency).

**Reposts:** a new listing whose key matches a *closed* job reopens that job, keeping its row (so the
user's status and notes carry over), and takes the repost's details and posting date, so it sorts as new.

**Untrusted input is limited where it enters (`Listing`)**, so one bad job is skipped or trimmed on its
own instead of failing a whole board's save: salaries outside 0–10,000,000 are dropped; titles and other
short text are cut to 500 characters and descriptions to 50,000; ids over 200 characters and URLs over
2,048 characters or with control characters are rejected; control and invisible Unicode characters
(direction overrides, zero-width) are removed from text; responses over 50 MB are refused. A job id already
stored under another board of the same source (one company configured twice) is skipped and counted.

**A board whose save fails** (for example a database error) is rolled back and logged in its `SourceRun`,
and the refresh continues with the next board.

**Closing** is tracked per source link, and a job is closed only when all its links are
(`app/ingest/closing.py`). For each board:
- `close = stored open ids − ids in today's full listing`, and `reopen = stored closed ids ∩ today's ids`;
- "today's ids" come from the board's *whole* listing, not the jobs that matched this dashboard, so
  refreshing a "designer" dashboard can't close data jobs;
- a job whose details are broken is not stored, but its id is read on its own (`external_id()`), so it
  still counts as listed and doesn't block the rest of the board;
- nothing closes when the source isn't a full listing, the fetch failed, a job's id couldn't be read, or
  the board returned no jobs. The reason is stored on the `SourceRun`;
- nothing compares dates with the clock, so time off never closes anything.

## Alternatives considered
- **A non-unique key that merges only across different boards:** keeps two identical postings on one
  board apart, but the database would no longer enforce "no duplicates". Revisit only if real data shows
  harmful merges.
- **A description hash in the key:** would break cross-source merges, because every source formats the
  description differently.
- **Aggressive normalization** (country synonyms, dropping "Labs", stemming): more merges, but a *false*
  merge hides a real job and shares one status between two jobs. A missed merge only shows a job twice.
- **Closing after N days unseen:** closes everything after a long time off, the exact case FR-7 forbids.
- **Storing every fetched job:** thousands of unrelated rows in order to close jobs. The board's id list
  in memory is enough.

## Consequences
- Two postings of the same role with the same title and location at one company become one job with two
  links (usually several openings of one role).
- Some real duplicates stay unmerged ("US" vs "USA"). Changing the rules later means rewriting existing
  keys in a data migration, which must handle collisions.
- Search APIs (Stage 9) aren't full listings. They need a "missed N refreshes" counter on
  `job_source_link`, added with its own migration then.
- A board with a permanently unreadable job id never closes its jobs. The `SourceRun` row shows why.
- The key uses the company's display name from config, so a board can only merge into another board's job
  when both are configured under the same name. A stale token under the same name (e.g. a company's old
  Lever board after it moved to Greenhouse) could attach to the real job. Its URL stays its own and closing
  stays per board, so the impact is small; logging cross-source merges is left for later.

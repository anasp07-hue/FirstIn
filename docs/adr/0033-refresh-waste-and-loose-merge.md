# 0033. SmartRecruiters stops at the age window; loose cross-source merge

Date: 2026-12-05
Status: Accepted

## Context
Two problems found in the data after Stage 9 (personal-use polish, 2026-12-05).

**SmartRecruiters was most of a refresh's time for none of its jobs.** On the last full refresh
(2026-11-04) its 251 boards took 49 minutes (Greenhouse's 752 took 13) and matched 0 jobs; no
SmartRecruiters job has ever been stored. ADR 0025 reads every summary page so the ids are the
board's full listing (for closing): 767 pages for 60,545 postings. The biggest boards are staffing
agencies whose postings are from 2016–17 and never removed. A live check showed summaries come
newest first by `releasedDate`, and the filters drop anything older than `search.max_age_days`
(30) anyway. The API's `q` parameter does filter, but by full text and loosely (313 hits for
"intern" on one agency board), so it doesn't save much and would make closing per keyword.

**The same job from two sources stayed two rows** when the location was written differently. The
canonical key (ADR 0008) is exact by design: "New York" (Greenhouse) and "New York, NY, US" (Jooble),
"Los Angeles, CA" and "Los Angeles, California, US", "US" and "United States", and a search API's
country-only "US" against the board's "Hybrid - San Francisco, CA". Five such pairs were open. Each
was a company board (or Himalayas) plus a search API's snippet.

The user also asked about companies with more than one board in `companies.yaml` (34 of them).
Those are different boards with different jobs (DoorDash USA and Canada, campus boards, one MLB
team each), so none were removed; a job on two of them is the job-level case above.

## Decision
- **SmartRecruiters pages until the first page that reaches postings older than
  `search.max_age_days`**, and drops summaries older than the cutoff even from the last page read.
  The ids are then the full listing *of the window*: a posting removed within the window closes as
  before, and one that ages out of it closes then (once, wherever the paging stopped). It stays
  `full_listing = True` and cacheable. A read stopped early must see no id twice and one
  `totalFound` on every page, or the fetch fails (a full read keeps the old distinct = totalFound
  check). Undated postings count as new. If the pages read aren't newest first, it doesn't stop
  early (unread pages can't be checked). Without `max_age_days`, every page is read.
  `build_sources` gets `max_age_days`.
- **A loose second look when the canonical key finds nothing** (`store.find_same_job`, used by
  refreshes and manual add): the one open job with the same normalised company and title, from
  another source, whose location is *compatible* (`app/ingest/places.py`): one location's words fit
  inside the other's, after work-mode words ("Hybrid", "Onsite", "in") go, US state names become
  codes, every spelling of the country becomes "us", and a state code implies "us". So "US" fits
  "San Francisco, CA" but not "Toronto, Canada", and "Remote (US)" doesn't fit "Remote - Canada".
  An unstated location fits only a US or remote one. Two or more candidates: no merge. A job with a link from the same source is never a
  candidate (one source listing a title twice is two postings), nor is an unverified source's job
  (HN, ADR 0029). The stored keys don't change, so there's no migration.
- **`python -m app.ingest --merge-duplicates [--dry-run]`** merges pairs already stored, with the same
  rule, checked from both jobs' sides (so a third posting with the same title doesn't get left
  behind while two merge). The job whose best link ranks higher is kept; the other's links, dashboards, application and
  tailored resumes move to it and its row is deleted (its score with it). A pair where both have an
  application or both have tailored resumes is reported and left alone.

## Alternatives considered
- **Turn SmartRecruiters off, or drop agency boards from `companies.yaml`.** Simplest, but loses the
  source (broad coverage is a goal) and needs a list kept by hand. The age window removes the waste
  without choosing boards.
- **SmartRecruiters as `full_listing = False` (close by age, like Remote OK).** Same request savings,
  but a posting removed within the window would stay open until it aged out.
- **Better normalisation inside the canonical key.** Exact keys stay predictable, but every stored
  key would need recomputing (a data migration that merges collisions), and "US" vs
  "San Francisco, CA" can't be one key anyway: it's a containment, not an equality.
- **Merge on company and title alone.** Would also fold one source's per-city copies (CAI's 51 Adzuna
  rows), but merges different offices' postings (Stripe's) into one row.

## Consequences
- Live sample of 25 SmartRecruiters boards: 42 requests instead of 89 pages, 41 s; scaled, ~7 min for
  all 251 instead of 49. A fresh full refresh is now bounded by Greenhouse (~13 min, 752 boards at
  1 request/s); Stage 10's background refresh is what hides that.
- SmartRecruiters jobs now close when they age past `max_age_days`, which company boards otherwise
  never do (ADR 0008's "time alone never closes" now has this exception).
- `--merge-duplicates` merged 5 pairs on the author's database (2026-12-05); a second run found none.
- A source listing one job once per city (CAI: 51 Adzuna rows) is still one row per city. Not a
  cross-source duplicate; left as is.
- Known limits (code review, 2026-12-05): a bare "Remote" fits "Remote - Canada" (it says no
  country); a SmartRecruiters board whose every posting has aged out returns an empty listing,
  which closing distrusts, so its stored jobs stay open until it posts something new (no
  SmartRecruiters job has been stored so far).
- A loose merge can still be wrong (the same title at two offices of a company where only one is on
  the board we fetch). The one-candidate rule and the same-source exclusion keep that rare; a wrong
  merge shows as one row with two links on the job page.

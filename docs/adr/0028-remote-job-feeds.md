# 0028. Remote-job feeds: Remote OK and Himalayas; Remotive and Arbeitnow not built

Date: 2026-11-04
Status: Accepted

## Context
Stage 9c adds the remote-job feeds from spec FR-4: Remotive, Remote OK, Himalayas and Arbeitnow. On
2026-11-04 I read each API's docs and terms and made one live request to each. Their docs and the live
responses differ from what FR-4 assumed:

- **Remotive** documents "all active remote jobs", but its free API returns 11 jobs (`total-job-count: 11`),
  a rotating sample with no internships. The full feed is a paid private API. Its terms also advise at
  most 4 fetches a day and threaten to cut access over attribution.
- **Remote OK** returns only its newest ~100 jobs (about three months), as one array whose first item is
  a legal notice. It asks for a link back and the name "Remote OK" wherever the data is shown, and no logo.
- **Himalayas'** full feed has over 100,000 jobs at 20 a request. Its search endpoint takes a keyword and
  an employment type (`Intern`), 20 a page, sorted only roughly by recency. There's no key; keyless
  callers share one public allowance, and a free key gives 60/min and 10,000/day. Its terms ask to use
  `applicationLink` unchanged, show a link to Himalayas, keep the jobs in your own app, and drop expired
  jobs.
- **Arbeitnow** has 300 jobs a page across many pages, mostly German. Only 22 of the newest 300 are remote.

## Decision
- **Remote OK** (`app/sources/remoteok.py`) is a feed read in the company-board pass, but it isn't a full
  listing. A job missing from the newest 100 hasn't closed, so its jobs close by age (`plan_by_age`, which
  already handled any non-full-listing source).
  - Keywords are matched locally.
  - Text that arrived double-encoded ("MÃ¼nchen") is repaired only when it round-trips.
  - Only salaries that look yearly are kept (≥ 10,000 USD).
- **Himalayas** (`app/sources/himalayas.py`) is a `SearchSource`, like the search APIs in ADR 0026. That
  gives it one search per keyword (`max_keywords` 5, `max_pages` 3), a since-date, a fingerprint, and
  closing by age.
  - An internship search sends `employment_type=Intern`.
  - Because the order is only roughly by date, a page stops the search only when all of it is older than
    the since-date.
  - Expired jobs are dropped, `applicationLink` is the job's link, and only annual salaries are kept.
  - An optional `HIMALAYAS_API_KEY` goes in an `Authorization: Bearer` header (`PoliteHttp.get_json`
    gained `headers=`) and is scrubbed from errors.
  - It has no call budget: the public allowance isn't published, and a 429 is retried after
    `Retry-After`, then the search is "incomplete".
- **Link rank 1** for both, like The Muse. They're re-posts, so a company board's copy of the same job
  owns the details and the Apply link.
- **Credits:** `components/source-credit.tsx` replaces the Adzuna-only credit. It shows "via Remote OK"
  linked to remoteok.com (no logo, no `nofollow`) and "via Himalayas" linked to himalayas.app, on job rows
  and the job page, next to each listing's own link.
- **Remotive and Arbeitnow are not built.** Remotive's 11-job sample isn't worth a source plus a call
  budget, and Arbeitnow's mostly German jobs rarely pass a US search. Both are noted in FR-4, like USAJOBS.

## Alternatives considered
- **Remotive as a full listing with a 4-a-day budget.** This was the plan until the live response showed
  11 jobs. A rotating sample also can't be a full listing: jobs leaving it would be closed while still
  open. The budget code written for it was dropped, since nothing else needed it.
- **Himalayas' browse feed (`/jobs/api`, a cursor through everything).** It's the only way to get a full
  listing, but over 100,000 jobs at 20 a request is more than 5,000 requests a refresh.
- **Stopping Himalayas' paging at the first job older than the since-date.** Live pages aren't strictly
  ordered, so this would miss newer jobs further down a page.
- **Arbeitnow's newest pages, filtered locally.** It's cheap, but you chose to skip it for the few matches.

## Consequences
- The first live refresh (2026-11-04) added 30 internships from Himalayas. Remote OK matched none (its
  newest 99 jobs had no software internships), but it costs one request a refresh.
- Himalayas uses at most 15 requests per dashboard refresh; with several dashboards, the shared public
  allowance may give 429s. The free key fixes that.
- Feed jobs are all remote. Their locations are country lists or free text, so they reach a US search
  through `remote: include` rather than the location filter, which doesn't recognise "United States"
  (see the polish item on US states).
- Expired Himalayas jobs are dropped from each fetch, but `expiryDate` isn't stored: a stored job closes by age
  (`max_age_days`, 30 by default, earlier than its ~60-day expiry). With no age limit, an expired job would stay
  open (polish list).
- Remotive or Arbeitnow can be added later with the same adapter patterns: a not-full-listing feed in the
  board pass, or a search source.

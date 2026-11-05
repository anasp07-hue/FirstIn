# 0029. Community lists: SimplifyJobs' listings.json and HN "Who is hiring?"

Date: 2026-11-05
Status: Accepted

## Context
Stage 9d adds the community lists from spec FR-4: the SimplifyJobs internship and new-grad repos on
GitHub, and Hacker News' monthly "Ask HN: Who is hiring?" thread. FR-4 expected both to need tolerant
parsers for semi-structured text. A live look on 2026-11-05 found:

- **SimplifyJobs.** Each repo's README tables are generated from `.github/scripts/listings.json`, a
  structured file with every job the list has ever had: ~17,700 rows (13 MB) for internships, 5,400 of
  them `active`; ~19,000 for new grad (3,200 active). Each row has a title, company, locations, the
  employer's own URL, `date_posted`, terms ("Summer 2027"), category, degrees and sponsorship, but **no
  description**. The repos have no license file. `Summer2026-Internships` has been renamed
  `Summer2027-Internships` (the old URL redirects). 263 ids are in both lists.
- **1,024 of the 5,400 active internships link to a Greenhouse, Lever, Ashby, SmartRecruiters or
  Workable board already in `data/companies.yaml`** (that list was grown from these repos in 9a). The
  cross-source key (ADR 0008) would rarely merge them: the list writes "SF" and "NYC" where boards write
  "San Francisco, CA".
- **HN.** Algolia's API finds the newest thread by the `whoishiring` account
  (`search_by_date?tags=story,author_whoishiring`) and returns it with every comment in one request
  (`/items/<id>`, ~340 KB, 192 top-level posts in November). 172 posts start with a first line like
  `Company | Role | Location | REMOTE | Full-time | URL`, in varying order. Many name several roles or
  none ("Multiple roles"), and many give only an email address. Only 19 mention interns.

## Decision
- **SimplifyJobs reads `listings.json`, not the README** (`app/sources/simplify.py`). One request per
  list from raw.githubusercontent.com, no key.
  - Lists are set in `sources.simplify.lists` as `name: {repo, job_type}`. The name is the board in the
    database, so a yearly repo rename doesn't change any ids.
  - It's a **full listing**: rows that are no longer `active` (or are hidden) are left out, so their jobs
    close like a company board's.
  - A list whose `job_type` isn't in `search.job_types` is "not run", so an internship search never
    downloads the new-grad file.
  - **Rows on a board we already fetch are skipped** (`app/sources/board_urls.py`: `board_ref(url)` reads
    the ATS and token from the five public board hosts). The board's copy has the full description.
  - With no description, `normalize()` writes the row's few facts (category, terms, degrees,
    sponsorship) as the description, worded so scoring's sponsorship and degree checks can read them.
  - "SF", "South SF", "NYC" and "LA" are expanded, so a "San Francisco" location filter matches.
  - **Link rank 3**, below Adzuna's and Jooble's snippets: any other copy of the job owns its details.
- **HN reads the newest "Who is hiring?" thread** (`app/sources/hn.py`), two requests, no key.
  - The title must start with "Ask HN: Who is hiring?", so the "Who wants to be hired?" thread, posted
    at the same time, is never taken.
  - Each top-level post is one job; replies and deleted posts aren't jobs. The job's link is the HN post
    itself.
  - It's a **full listing** for the month: a deleted post closes, and last month's posts close once the
    new thread is out.
  - **A tolerant first-line parser** (`parse_header`) splits on `|`.
    - The first field is the company, minus a trailing "(YC S11)".
    - Every field naming a role joins the title.
    - The other fields are read as a URL, job type, note (salary, visa, hours), workplace (REMOTE /
      ONSITE / HYBRID) or place.
    - A post without a role in its first line raises in `normalize()`, so the runner logs it and counts
      it as skipped.
  - **Never merged with another source's job** (`UNVERIFIED_SOURCES` in `app/sources/base.py`; the
    key gets the post's id in `store.listing_key`), and link rank 4, last. A post's company, title
    and location are typed by whoever posts it. Merging by them would let a stranger copy a real job
    (say, a SimplifyJobs row) and take over its row: its text, and its "Open listing" link pointing
    to their comment. This was found in the Stage 9 security review; at first HN merged at rank 1.
- **Title keywords match their plural** (`has_keyword`, `excluded_word`): "software engineer" now
  matches "Software Engineers", the usual way HN posts name roles. Places don't, so "LA" doesn't match
  "Las Vegas".
- Both show a "via ..." credit (`components/source-credit.tsx`).

## Alternatives considered
- **Parsing the SimplifyJobs README tables.** That's what FR-4 planned. The README is generated from
  `listings.json`, so parsing it adds an HTML/Markdown parser and its breakage for the same data.
- **A general "same URL means the same job" rule in `store.py`**, instead of skipping rows by URL. It
  would also merge Himalayas' and Remote OK's re-posts of board jobs. But which job a link joins would
  depend on which source is saved first in a refresh, and a URL-to-job index is a schema change. Skipping
  is local to one adapter. It can be revisited if re-posts from other sources show up twice.
- **One HN job per role.** A post's roles are written many ways ("Software Engineers (SRE, ML,
  backend)"), so splitting them would invent jobs. One job per post, titled with all its roles, still
  matches any keyword in it.
- **HN jobs closing by age instead of as a full listing.** The monthly thread is the complete set of
  that month's posts, so the board rules (FR-7) apply directly.

## Consequences
- First live run (2026-11-05): SimplifyJobs read 4,355 open internships and skipped 1,026 that are on our
  company boards. 77 matched a three-keyword internship search with your filters, including Meta's
  internships, which have no public board.
- About 4,300 SimplifyJobs jobs have no real description, so they score on the title and a few facts. This
  makes the "little evidence" scoring item on the polish list matter more.
- HN: 129 of 192 November posts were read. The other 63 have no role in their first line ("Multiple
  roles", prose, or "Location: ..." posts that belong in the other thread). Each skip is a log line.
  Locations are best effort: a field of prose can end up as the location.
- 289 active internships are on public boards that aren't in `data/companies.yaml`. Adding those boards is
  config only and would give the jobs full descriptions.
- A board added to `companies.yaml` later closes its SimplifyJobs copies on the next refresh, and the
  board's own copies arrive as new jobs (a status set on the old copy doesn't carry over).
- A SimplifyJobs row is skipped when its URL is on one of our boards, whatever that board returns.
  - If the board fails in a refresh, the job is missing until the next one.
  - If SmartRecruiters' `smartrecruiters_max_details` cap leaves the job listed-only, it's missing
    either way.
- HN posts must put the company first ("Senior Engineer | Acme" stores the wrong company). A
  tech-stack field ("Python, Go") can become the location and fail a location filter.
- "SF"/"NYC"/"LA" are expanded only in the SimplifyJobs adapter. Doing it once in
  `dedupe.normalize_location` and the location filter belongs with the US-states polish item.
- `SkippableSource.skip_reason` is asked before the session cache, so a list turned off (or not
  searched) since it was cached doesn't run from the cache.
- An HN post for a job we already have from a board shows as a second row ("via Hacker News"). That
  duplicate is the price of not trusting self-asserted details.
- Security review (2026-11-05): The Muse (ADR 0026) is read once per dashboard, so without
  `MUSE_API_KEY` its requests are spaced 7.2 s apart (`http.host_intervals`), under its 500-an-hour
  keyless limit. A refresh's error and reason text is scrubbed of keys before the API returns it,
  not only in the run log.

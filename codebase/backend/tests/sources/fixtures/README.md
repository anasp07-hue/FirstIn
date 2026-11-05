# Adapter fixtures

Real responses from the public job-board APIs, saved on 2026-09-27 and trimmed to a few jobs
chosen to cover each source's quirks. Tests read these instead of calling the APIs.

| File | Came from | Jobs chosen to cover |
|---|---|---|
| `greenhouse.json` | `boards-api.greenhouse.io/v1/boards/discord/jobs?content=true` | remote-only location, "SF or Remote", two cities, escaped HTML |
| `lever.json` | `api.lever.co/v0/postings/{zoox,spotify}?mode=json` | yearly salary, hourly wage, remote, hybrid with two locations |
| `ashby.json` | `api.ashbyhq.com/posting-api/job-board/{ramp,linear}?includeCompensation=true` | hybrid with remote secondary location, on-site CAD salary, monthly intern pay, remote |
| `smartrecruiters.json` | `api.smartrecruiters.com/v1/companies/{Wix2,Canva,ServiceNow}/postings` (summaries) and `.../postings/{id}` (details), saved 2026-10-19 | `postings`: one page of 6 summaries; `details`: 5 of them in full. Hybrid with a blank region, remote city "Remote", remote flag, intern, contract, a section without `text`, a company blurb; one summary has no detail |
| `adzuna.json` | `api.adzuna.com/v1/api/jobs/us/search/1?title_only=software engineer intern&max_days_old=14&sort_by=date&results_per_page=5`, saved 2026-11-03 | estimated salary (`salary_is_predicted: "1"`), real salary, contract + intern title, `area` with a county; the third job's location and title were edited (state-only `area`, "Remote" in the title). The app_id in `redirect_url` is replaced by `***` |
| `himalayas.json` | `himalayas.app/jobs/api/search?q=software engineer&employment_type=Intern&sort=recent&page=1` and the same without `employment_type`, saved 2026-11-04 | a US-only intern job; a many-country intern job (country list cut to 6); an hourly salary; an annual salary; a copy of the first job edited to have expired (`expiryDate` in the past, new guid and title). Descriptions cut to 1,500 characters, excerpts to 200, emails replaced, logos blanked |
| `hn.json` | `hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring` (`search`, four hits, "Who wants to be hired?" moved first) and `/api/v1/items/50338728` (`item`, November 2026), saved 2026-11-05 | ten posts: the standard first line with a link, REMOTE (US) after a city, no role (skipped), an intern post, the location before the role, "(YC S11)", prose (skipped), a newline inside the first line and several roles, ONSITE with cities, a full-time post that mentions interns; one reply (not a job) and one deleted post. Authors replaced with `userN`, each post cut to its first three paragraphs |
| `jooble.json` | `POST jooble.org/api/{key}` with `{"keywords": "software engineer intern", "location": ""}`, saved 2026-11-03 | HTML snippet, `&nbsp;`, negative id, free-text salary, 7-digit fractions in `updated`; the third job's company was blanked |
| `muse.json` | `www.themuse.com/api/public/jobs?level=Internship&category=Software Engineering&page=0`, saved 2026-11-03 | a list of two pages (`page_count: 2`): eight cities, "Flexible / Remote" with two levels, one city; descriptions cut to ~600 characters |
| `remoteok.json` | `remoteok.com/api`, saved 2026-11-04 | the legal-notice first item (cut to 400 characters); an intern job with mojibake ("MÃ¼nchen") and a monthly salary (4000); a full yearly salary; a blank location with an odd range (10000–120000); salary 0 = not given. Descriptions cut to 1,500 characters, emails replaced, logos blanked |
| `simplify.json` | `raw.githubusercontent.com/SimplifyJobs/Summer2026-Internships/dev/.github/scripts/listings.json` (now Summer2027-Internships), saved 2026-11-05 | eight rows, unchanged: Greenhouse and Lever URLs (skipped when that board is ours), a Greenhouse embed URL without a company, "SF", a Workday URL with five cities, "Does Not Offer Sponsorship", terms "N/A", `active: false`, `is_visible: false` |
| `workable.json` | `apply.workable.com/api/v1/widget/accounts/{huggingface,blueground,skroutz}?details=true`, saved 2026-10-19 | remote, blank city, null city, on-site, blank employment type (account name and blurb replaced) |

The Lever and Ashby files combine jobs from two companies into one response, so one file covers
all the cases. To refresh a fixture, fetch the URL again, keep jobs covering the same cases, and
update the expected values in the tests.

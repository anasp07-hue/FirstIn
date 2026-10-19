# Adapter fixtures

Real responses from the public job-board APIs, saved on 2026-09-27 and trimmed to a few jobs
chosen to cover each source's quirks. Tests read these instead of calling the APIs.

| File | Came from | Jobs chosen to cover |
|---|---|---|
| `greenhouse.json` | `boards-api.greenhouse.io/v1/boards/discord/jobs?content=true` | remote-only location, "SF or Remote", two cities, escaped HTML |
| `lever.json` | `api.lever.co/v0/postings/{zoox,spotify}?mode=json` | yearly salary, hourly wage, remote, hybrid with two locations |
| `ashby.json` | `api.ashbyhq.com/posting-api/job-board/{ramp,linear}?includeCompensation=true` | hybrid with remote secondary location, on-site CAD salary, monthly intern pay, remote |
| `smartrecruiters.json` | `api.smartrecruiters.com/v1/companies/{Wix2,Canva,ServiceNow}/postings` (summaries) and `.../postings/{id}` (details), saved 2026-10-19 | `postings`: one page of 6 summaries; `details`: 5 of them in full. Hybrid with a blank region, remote city "Remote", remote flag, intern, contract, a section without `text`, a company blurb; one summary has no detail |
| `workable.json` | `apply.workable.com/api/v1/widget/accounts/{huggingface,blueground,skroutz}?details=true`, saved 2026-10-19 | remote, blank city, null city, on-site, blank employment type (account name and blurb replaced) |

The Lever and Ashby files combine jobs from two companies into one response, so one file covers
all the cases. To refresh a fixture, fetch the URL again, keep jobs covering the same cases, and
update the expected values in the tests.

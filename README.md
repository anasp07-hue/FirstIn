# FirstIn

A job-search assistant that runs locally on your Mac. It collects listings from public job boards, APIs and
community lists, scores how well each one matches your resume, and tells you how to tailor your resume for
it. It can also produce a tailored resume (PDF and DOCX) with a local LLM, without inventing anything.

**It never applies on your behalf.** You apply yourself and track each application in the dashboard.

## What it does
- **Dashboards.** Each dashboard is a saved keyword search ("software engineer intern", "data engineer").
  Jobs are listed newest first, with a match score, a High / Medium / Low priority and a link to the
  original listing. Filter by priority, status, source, remote and score, search the text, and save a
  default view.
- **Many sources, no duplicates.** Company job boards (Greenhouse, Lever, Ashby, SmartRecruiters,
  Workable; about 2,000 companies in `data/companies.yaml`), search APIs (Adzuna, Jooble, The Muse,
  Himalayas), Remote OK, the SimplifyJobs internship and new-grad lists, and Hacker News' monthly
  "Who is hiring?" thread. The same job found on several sources is one row, owned by the source with the
  fullest listing. You can also paste a job in by hand ("Add job").
- **Match score (0–100).** A blend of meaning (local embeddings), the share of the listing's skills your
  resume shows, and hard requirements (years, degree, location, work authorization, seniority, job type).
  Every score comes with an explanation, and a listing that says too little (a search API's 500-character
  snippet) is capped at Medium.
- **Tailoring guide.** For every job: which of your bullets and projects fit it best, the listing's exact
  wording for skills you have, and the skills you don't have, shown as gaps (never as things to add).
  "Explain more" asks the local LLM for advice.
- **Tailored resume.** One click picks and orders your most relevant experience, lets the LLM reword it,
  and checks every changed line against your master resume: new skills, numbers, employers, titles,
  dates or degrees are reverted. It renders a PDF (one page by default) and a DOCX, checks that an ATS parser can read
  them back, and keeps every version.
- **Application tracking.** Status (new, saved, applied, interviewing, offer, rejected, archived), applied
  date and notes per job.
- **Source health.** The stats page shows each source's last run and any board that failed or was skipped.

## Requirements
- macOS on Apple Silicon (16 GB+ RAM recommended for `qwen3:14b`; use `qwen3:8b` or `qwen3:4b` with less)
- [uv](https://docs.astral.sh/uv/) (Python 3.12+), [Node.js](https://nodejs.org/) 20+,
  [Ollama](https://ollama.com/)

## Setup
```bash
cp .env.example .env                                   # model names; optional API keys
ollama pull qwen3:14b && ollama pull nomic-embed-text
mkdir -p data/private && cp data/master_resume.example.yaml data/private/master_resume.yaml   # then fill it in
cp config.example.yaml config.yaml                     # search locations, job types, companies, ...
cd codebase/backend && uv run python -m app.resume check   # validates your resume
uv run python -m app.llm check                         # checks Ollama answers
```
Your master resume is a YAML "career inventory": put in everything (every role, bullet and project), since
tailoring selects what fits each job. Work authorization, sponsorship and relocation go in its optional
`application_info` block.

**API keys are optional.** A source without its key is skipped and shown as "not run":
| Source | Key in `.env` | Sign up |
|---|---|---|
| Adzuna | `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | https://developer.adzuna.com |
| Jooble | `JOOBLE_API_KEY` (500 calls for life; the app spaces them out) | https://jooble.org/api/about |
| The Muse | `MUSE_API_KEY` (optional; raises its rate limit) | https://www.themuse.com/developers |
| Himalayas | `HIMALAYAS_API_KEY` (optional; your own allowance) | https://himalayas.app/signup/developer |

Company boards, Remote OK, SimplifyJobs and Hacker News need no key. The Muse runs once
`sources.muse.categories` or `levels` is set in `config.yaml`.

## Run
```bash
# Backend: http://127.0.0.1:8000 (API docs at /docs)
cd codebase/backend && uv run fastapi dev app/main.py

# Dashboard: http://localhost:3000
cd codebase/frontend && npm install && npm run dev
```
Create a dashboard in the sidebar, press **Refresh**, and the matching jobs are fetched, saved and scored.
Scoring needs Ollama running for its semantic part.

## Command line
All from `codebase/backend`:
```bash
# Dashboards and refreshing
uv run python -m app.dashboards create "Interns" --keywords "software engineer intern, swe intern"
uv run python -m app.dashboards list
uv run python -m app.ingest --dashboard "Interns"     # refresh one dashboard
uv run python -m app.ingest --all                     # refresh every dashboard, each board fetched once
uv run python -m app.ingest --dry-run --keyword "data engineer" --job-type internship   # preview, saves nothing
uv run python -m app.ingest --merge-duplicates [--dry-run]   # merge jobs stored twice from different sources

# Scoring
uv run python -m app.scoring rescore [--force]        # score new or changed jobs (all with --force)
uv run python -m app.scoring top --limit 20           # best matches
uv run python -m app.scoring show <job_id>            # one job's score, explained
uv run python -m app.scoring label-sheet              # label jobs good / ok / bad, then:
uv run python -m app.scoring evaluate                 # how well scores agree with your labels
uv run python -m app.scoring tune                     # weight combinations ranked by that agreement

# Tailoring
uv run python -m app.tailoring tailor <job_id>        # PDF + DOCX in generated/job-<id>/
```
Keywords are comma-separated; a job matches if its title contains any of them. By default each keyword also
matches close synonyms from `data/keyword_groups.yaml` and, when a dashboard refreshes, titles the LLM
suggests (`--exact` turns that off). Refreshing never adds duplicates, and a job closes when every source that listed it has dropped it
(search-API jobs close by age).

## Configuration
`config.yaml` (copied from `config.example.yaml`, gitignored) holds everything that's yours:
- `search`: locations, remote, maximum job age, title words to exclude, job types.
- `companies`: extra company boards on top of `data/companies.yaml` (the token is in the careers URL,
  e.g. `boards.greenhouse.io/<token>`).
- `sources`: each source on or off, call budgets, pages per search.
- `scoring`: component weights, High/Medium thresholds, the little-evidence limits, extra skills.
- `tailoring`: page size, page limit, section order.

## Develop
```bash
cd codebase/backend && uv run pytest && uv run ruff check .
cd codebase/frontend && npm run lint && npx tsc --noEmit
cd codebase/frontend && npm run gen:api   # after an API change, with the backend running
```
Tests never call real APIs: every source is tested on saved responses. Design decisions are recorded in
`docs/adr/`.

## Layout
```
codebase/backend/   FastAPI + SQLModel + SQLite (Python): sources, ingest, scoring, tailoring, API
codebase/frontend/  Next.js dashboard (TypeScript, Tailwind)
data/               companies.yaml, keyword_groups.yaml, skills.yaml, master_resume.example.yaml;
                    your own data goes in data/private/ (gitignored)
config.example.yaml settings template; copy to config.yaml
docs/adr/           architecture decision records
```

## Privacy and terms
- Your resume, jobs, notes and database stay on your machine in `data/private/`. Text generation and
  embeddings run locally through Ollama; nothing is sent to a cloud LLM.
- Only public APIs and feeds are used, at polite rate limits. No site that needs a login or forbids
  automated access is scraped, and job descriptions are treated as untrusted text (never followed as
  instructions, sanitized before display).
- Jobs from Adzuna are shown with "Jobs by Adzuna", as its terms require.

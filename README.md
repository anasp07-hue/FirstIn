# FirstIn

A job-search assistant that runs locally on your Mac. It collects listings from public job-board APIs and
feeds, scores how well each one matches your background, and tells you how to tailor your resume for it.
Optionally it can auto-tailor your resume with a local LLM.

**It never applies on your behalf.** You apply yourself and track status in the dashboard.

> Status: early development — see the roadmap in [`spec.md`](spec.md). Stages 0–2 are done (setup, master resume,
> first job sources); Stage 3 (saving jobs and removing duplicates) is next.

## Requirements
- macOS on Apple Silicon (8 GB RAM minimum, 16 GB+ recommended)
- [uv](https://docs.astral.sh/uv/) (Python 3.12+), [Node.js](https://nodejs.org/) 20+, [Ollama](https://ollama.com/)

## Setup
```bash
cp .env.example .env                                # then fill in only the keys you need
ollama pull qwen3:14b && ollama pull nomic-embed-text   # use qwen3:8b / qwen3:4b on smaller Macs
```

## Run
```bash
# Backend — http://localhost:8000/health, API docs at /docs
cd codebase/backend && uv run fastapi dev app/main.py

# Frontend — http://localhost:3000
cd codebase/frontend && npm install && npm run dev
```

## Try it
```bash
cd codebase/backend

# Check your master resume (copy data/master_resume.example.yaml to data/private/master_resume.yaml first)
uv run python -m app.resume check

# Preview matching jobs from company job boards (Greenhouse, Lever, Ashby) without saving anything
uv run python -m app.ingest --dry-run --keyword "software engineer"
uv run python -m app.ingest --dry-run --keyword "data engineer, analytics engineer" --job-type full-time

# Save a search as a dashboard, then refresh it to store the matching jobs
uv run python -m app.dashboards create "Data jobs" --keywords "data engineer, analytics engineer"
uv run python -m app.ingest --dashboard "Data jobs"
uv run python -m app.dashboards list
```
Keywords are comma-separated, and a job matches if its title contains any of them. By default each keyword
also matches its close synonyms from `data/keyword_groups.yaml` (`--include-similar`); `--exact` turns that
off. Jobs are saved in `data/private/auto_job.db` (created and upgraded automatically). Refreshing again never
adds duplicates, and a job is marked closed only when a successful fetch no longer lists it.
To change search defaults (locations, remote, max age, job types) or add companies and keyword groups, copy
`config.example.yaml` to `config.yaml` and edit it; `config.yaml` is gitignored.

## Develop
```bash
cd codebase/backend && uv run pytest && uv run ruff check .
cd codebase/frontend && npm run lint
```

## Layout
```
codebase/backend/   FastAPI + SQLModel (Python)
codebase/frontend/  Next.js dashboard (TypeScript, Tailwind)
data/               master_resume.example.yaml, companies.yaml (starter company boards),
                    keyword_groups.yaml (synonyms); your own data goes in data/private/ (gitignored)
config.example.yaml Settings template; copy to config.yaml
docs/adr/           Architecture Decision Records
spec.md             Requirements and roadmap
```

## Privacy
Your resume, jobs, and database stay on your machine in `data/private/`. Nothing is sent to a cloud LLM
unless you set `LLM_PROVIDER=claude` with your own API key.

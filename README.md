# auto-job

A job-search assistant that runs locally on your Mac. It collects listings from public job-board APIs and
feeds, scores how well each one matches your background, and tells you how to tailor your resume for it.
Optionally it can auto-tailor your resume with a local LLM.

**It never applies on your behalf.** You apply yourself and track status in the dashboard.

> Status: early development — see the roadmap in [`spec.md`](spec.md). Stage 0 (setup) is done; Stage 1 (master resume) is next.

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

## Develop
```bash
cd codebase/backend && uv run pytest && uv run ruff check .
cd codebase/frontend && npm run lint
```

## Layout
```
codebase/backend/   FastAPI + SQLModel (Python)
codebase/frontend/  Next.js dashboard (TypeScript, Tailwind)
data/               master_resume.example.yaml; your own data goes in data/private/ (gitignored)
docs/adr/           Architecture Decision Records
spec.md             Requirements and roadmap
```

## Privacy
Your resume, jobs, and database stay on your machine in `data/private/`. Nothing is sent to a cloud LLM
unless you set `LLM_PROVIDER=claude` with your own API key.

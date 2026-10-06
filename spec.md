# auto-job — Specification & Roadmap

Part 1 is the **specification** (what the finished system does). Part 2 is the **roadmap** (the order to build
it in, one stage at a time, with a ready-to-paste prompt and acceptance criteria for each stage).

---

# Part 1 — Specification

## 1. Overview
A local tool that collects job listings from public job-board APIs and feeds, scores how well each fits
the user, and **tells the user how to tailor their resume** for each listing. If the user wants, it can also
**auto-tailor** the resume with the local model (Qwen). Jobs are grouped into **dashboards**, one per
keyword search the user creates. Every job links to its original listing. **The tool never submits an
application.** The user applies manually and tracks status in the dashboard. An optional, opt-in
**auto-fill** button (FR-24b, Stage 8.5) can pre-fill a public application form from data the app already
holds, but the user reviews it and clicks Submit.

## 2. Goals / Non-goals
**Goals**
- Multiple dashboards, each holding the jobs for one keyword search, with no duplicate jobs in a dashboard
  and a link to every original listing.
- An explainable 0–100 match score for every job, turned into a **priority level** (High / Medium / Low).
- Newest listings first by default; filter by priority.
- A tailoring guide for every job that explains what to change in the resume for that listing.
- Optional one-click auto-tailored, ATS-friendly resume per job that stays truthful to the master resume.
- Track application status per job.
- Run at $0 by default (local models); cloud LLM optional.
- Serve as a learning project for systems design (ADRs, staged build).

**Non-goals**
- Submitting an application on the user's behalf. (Opt-in form auto-fill that stops before Submit is a feature, FR-24b; see ADR 0010.)
- Scraping LinkedIn, Handshake, Indeed, Glassdoor, or any site that needs a login or forbids automated access.
- Logging into job sites with the user's accounts or bypassing CAPTCHAs/bot protection.
- A hosted/cloud multi-tenant service or user accounts (each person runs their own local copy).
- Cover letters (possible later).

## 3. Users & distribution
- Anyone who clones the repo and runs it **locally on their own Mac** — one person per install, with their own
  data, resume, and config. The project author is the first user; others follow once it's polished.
- Target: macOS on Apple Silicon (M1+), 8 GB RAM minimum, 16 GB+ recommended. Intel Macs best-effort.
- Nothing personal is hardcoded: no paths, names, companies, or keywords in code — all from config/data.
- First-run onboarding: check prerequisites (uv, Node, Ollama), pick an Ollama model based on the machine's
  RAM, import the user's resume, and set search preferences.
- Setup is one documented command (`./scripts/setup.sh`) until containerized; Docker packaging comes last,
  once the app is solid on the author's machine.

## 4. Functional requirements

### 4.1 Master resume
- **FR-1** Store the resume as structured YAML at `data/private/master_resume.yaml` (contact, summary,
  education, experience[{company, title, dates, location, bullets[]}], projects[], skills{category: [..]},
  certifications[]). It is a **career inventory**: no length limit, so it may hold more bullets and projects
  than fit on one page, and tailoring selects the most relevant ones per job.
- **FR-2** Validate it with a Pydantic schema; clear errors on invalid fields.
- **FR-1a** Optional `application_info` block in the master resume: `work_authorization`, `authorized_countries`, `needs_sponsorship`,
  `open_to_remote`, `willing_to_relocate`, `preferred_locations`, `earliest_start`, and optional standard
  answers (e.g. how you heard about us). Everything is optional and sensitive items (demographics) are never
  required. Scoring (FR-10) reads it for the work-authorization and location checks; a missing value counts
  as "unknown" and is neutral. Auto-fill (FR-24b) reads it too. It lives in the resume file, not `config.yaml`.
- **FR-2a** Import: convert an existing PDF/DOCX resume into that YAML (text extraction + LLM-assisted
  structuring), then show it for review and correction before saving. The YAML stays the source of truth.
- **FR-2d** Build from scratch: a Profile page where the user writes free-form notes about their experience and
  projects. The configured LLM turns them into a draft `master_resume.yaml`, shown on the same review/edit
  screen as FR-2a and saved only when the user confirms. The draft may only structure and rephrase what the
  user wrote, never add to it. The notes themselves are never used by scoring or tailoring.

### 4.1b Onboarding & settings
- **FR-2b** First-run wizard (dashboard page): prerequisite check, model recommendation by RAM
  (≤8 GB → `qwen3:4b`, 16 GB → `qwen3:8b`, 18 GB+ → `qwen3:14b`; overridable), resume import, search preferences.
- **FR-2c** Settings page to edit search preferences, company board list, score weights, and LLM provider/key.

### 4.2 Job discovery
- **FR-3** Each source is an adapter implementing `JobSource.fetch(query) -> list[RawJob]` and
  `normalize(RawJob) -> Job`.
- **FR-4** Sources: only public APIs and feeds, never login-walled sites. They fall into four kinds, and
  the kind decides how a keyword search reaches them:

  | Kind | Sources | How keywords apply |
  |---|---|---|
  | Company ATS boards | Greenhouse (`boards-api.greenhouse.io`), Lever (`api.lever.co`), Ashby (`api.ashbyhq.com`), SmartRecruiters (`api.smartrecruiters.com`), Workable (`apply.workable.com`) | No search API. Fetch every job for each company in the config, then filter locally |
  | Search APIs | Adzuna (`api.adzuna.com`), USAJOBS (`data.usajobs.gov`), The Muse (`themuse.com/api`), Jooble (`jooble.org/api`) | Keyword sent in the query. Some need a free API key in `.env` |
  | Remote-job feeds | Remotive (`remotive.com/api`), Remote OK (`remoteok.com/api`), Himalayas (`himalayas.app/jobs/api`), Arbeitnow (`arbeitnow.com/api`) | Fetch the feed (or its search endpoint where one exists), then filter locally |
  | Community lists | SimplifyJobs internship and new-grad repos (`github.com/SimplifyJobs`), Hacker News "Who's Hiring" (`hn.algolia.com/api`) | Fetch the list or thread, parse it, then filter locally |

  Build order: company ATS boards → search APIs → remote feeds → community lists. A source whose API key
  is missing is skipped with a clear message, and the others still run. Each adapter follows that API's
  terms: rate limits, attribution (Remote OK requires a link back), and a descriptive User-Agent.
- **FR-4a** Manual add: paste a listing URL and description for a job found anywhere else. This is a
  copy-paste form. It does no scraping.
- **FR-5** Global search defaults: locations, remote preference, job type (full-time / part-time / internship /
  contract), seniority, exclude-keywords, max posting
  age. Each dashboard can override them (see FR-5a).
- **FR-5a** **Dashboards:** a dashboard is a saved keyword search (a name, one or more keywords, optional
  filter overrides, and an **"Include similar listings"** toggle, on by default). Keywords are entered in one
  box separated by commas (`software engineer, data engineer`); blanks and repeats are dropped, and a job
  matches if its title contains **any** of them. With the toggle off, only the exact keywords match; with it
  on, each keyword also matches its close synonyms from keyword groups and, from Stage 7, related roles
  suggested by the local LLM (cached, shown to the user, and editable). Refreshing a dashboard searches every enabled source for its keywords and adds matching
  jobs to it. The user can create, rename, refresh, and delete dashboards. Deleting a dashboard removes only
  its links to jobs, not the jobs themselves.
- **FR-6** **Dedupe.** The same job never appears twice in a dashboard, and the database never holds two
  copies of it:
  - exact on (source, external_id);
  - cross-source on a normalized (company, title, location) key. The system keeps one canonical job with
    all its source links;
  - one job can belong to several dashboards (its keywords matched more than one search). It is still one
    job, so its score, status, and notes are shared everywhere it appears;
  - a (dashboard, job) pair is unique, so re-running a search never adds a job to a dashboard twice.
- **FR-7** Ingest is idempotent: re-running never creates duplicates and updates changed fields. A job is
  marked `closed` only when (a) a *successful* fetch of a full-listing source (company boards, feeds) no
  longer contains it, or (b) it is missing from N consecutive successful refreshes of a search API
  (N in config). Time the laptop spends off never closes jobs.
- **FR-8** One failing source never stops the others; per-source run log (started, finished, fetched, new, errors).
- **FR-8a** **Session refresh:** the laptop isn't always on, so there is no always-on scheduler. When the
  backend starts (a new *session*), any dashboard last refreshed longer ago than `refresh_on_start_after_hours`
  (default 6) is refreshed automatically in the background. Every dashboard also has a manual "Refresh"
  button. Only one refresh runs at a time.

### 4.3 Match score
- **FR-9** Every new job is scored automatically, locally, for free.
- **FR-10** Score = weighted sum of:
  - semantic similarity (embeddings),
  - keyword coverage (required vs nice-to-have skills),
  - hard-requirement fit (years, degree, location/remote, work authorization, seniority).
  Weights live in config and are documented in an ADR.
- **FR-11** Store the components plus an explanation: matched keywords, missing keywords, requirement flags.
- **FR-12** Re-score all jobs when the master resume or weights change.
- **FR-13** A small hand-labeled evaluation set (~30 jobs rated good/ok/bad) to check score quality.
- **FR-13a** **Priority** is derived from the total score in three levels: **High**, **Medium**, **Low**.
  The thresholds live in config (default: High ≥ 65, Medium 55–64, Low < 55; tuned in Stage 4c, see ADR 0011). Priority is recalculated
  whenever the score changes.

### 4.4 Resume tailoring
Tailoring has two modes. The **tailoring guide** is always available: it is computed locally and costs
nothing. **Auto-tailor** is optional: the local model rewrites the resume, and it runs only when the user
clicks the button.

**Tailoring guide**
- **FR-13b** Every scored job has a tailoring guide on its detail page, built from the score explanation and
  the master resume without an LLM:
  - keywords from the listing that the user already has, and where they appear in the master resume;
  - keywords the resume phrases differently from the listing (e.g. "JS" vs "JavaScript"), with the
    listing's wording to use;
  - which existing bullets and projects are most relevant, so the user can move them up;
  - a suggested skills order;
  - required keywords the user does **not** have. These are listed so the user can see the gaps, never as
    something to add.
- **FR-13c** Optional "Explain more" button: the local model writes short, specific suggestions
  (for example, "lead with your X project, because the listing stresses Y"). The same untrusted-input rules
  apply as for auto-tailoring (FR-20).

**Auto-tailor**
- **FR-14** Triggered per job from the dashboard (never automatic). Uses the configured model (Qwen by default).
- **FR-15** The LLM returns JSON (summary; selected, reordered, and rephrased bullets per role; skills
  section), validated with Pydantic.
- **FR-16** **No fabrication**: output may not contain skills, employers, titles, dates, degrees, or numbers
  absent from the master resume. Enforced in code after generation; violations are rejected and shown.
- **FR-17** Render ATS-friendly DOCX and PDF: single column, standard headings, no tables/images/columns,
  standard font. Filenames like `Firstname_Lastname_Company_Title.pdf`.
- **FR-18** Show keyword coverage before vs after tailoring, and a diff of changed bullets.
- **FR-18a** ATS check: after rendering, extract the text from the PDF/DOCX as a parser would and verify it
  round-trips (standard headings, contact info in the body, parseable dates, bullets intact and in order).
  Report keyword coverage using the listing's exact phrasing, plus hard-requirement flags. Failures are shown
  on the job page.
- **FR-19** Keep every tailored version (versioned per job).
- **FR-20** Job description text is treated as untrusted input (prompt-injection-safe prompt structure).

### 4.5 Dashboard
- **FR-20a** Dashboard switcher: list of the user's dashboards (name, keyword(s), job count, new-since-last-visit
  count), plus create / rename / refresh / delete. An "All jobs" view shows every job once.
- **FR-21** Jobs table (per dashboard): title, company, location/remote, source(s), posted date, score,
  **priority badge**, status, **"Open listing" link**, tailored-resume download.
- **FR-22** **Default sort: newest posted first.** Filter by **priority (High / Medium / Low, multi-select)**,
  score range, source, status, remote, date; sort by any column; text search. Filters and sort are kept in
  the URL.
- **FR-23** Job detail page: full description, score breakdown and explanation, **tailoring guide**,
  auto-tailor button, versions, notes.
- **FR-24** Status workflow: new → saved → applied → interviewing → offer | rejected | archived; applied date, notes.
- **FR-24a** Never-submit rule: the app never clicks Submit/Apply for the user, never logs into job sites, and never
  bypasses CAPTCHAs or bot checks.
- **FR-24b** **Auto-fill application (opt-in, Stage 8.5).** A per-job "Auto-fill application" button on the job
  detail page. The default stays manual. It opens the public application form (Greenhouse, Lever, Ashby; no
  login) in a visible local browser window and fills fields from the master resume, `application_info` and the
  job's tailored resume file (upload). It never invents answers: fields it has no data for are left blank and
  listed. It stops before Submit; the user reviews and submits. The action is logged. See ADR 0010.
- **FR-25** Overview stats: jobs found per source/day, applications by status, average score, source health.

### 4.6 LLM providers
- **FR-26** `LLMProvider` interface: `generate_json(system, user, schema)`, `embed(texts)`.
- **FR-27** `OllamaProvider` (default: `qwen3:14b`, embeddings `nomic-embed-text`) and `ClaudeProvider`
  (optional, user's own `ANTHROPIC_API_KEY`), selected by `LLM_PROVIDER`. Embeddings always stay local.
- **FR-28** Log per-call model, latency, tokens, and cost (Claude only); running total on the dashboard.

### 4.7 Storage & retention
A *retention policy* is the set of rules for when stored data gets deleted.
- **FR-29** Raw API responses are cached gzip-compressed under `data/cache/` (gitignored) and used only
  during the current session (retries, re-parsing while debugging).
- **FR-30** When a new session starts, the previous session's raw cache is deleted before the new refresh.
- **FR-31** Everything the user cares about lives in SQLite at `data/private/auto_job.db`: jobs, dashboards,
  scores, application status, and tailored-resume metadata. Tailored DOCX/PDF files live in `generated/`.
- **FR-32** Closed jobs are deleted after `closed_job_retention_days` (default 30) **unless** the user
  saved or applied to them, or tailored a resume for them.

## 5. Data model (initial)
| Table | Fields |
|---|---|
| `Job` | id, canonical_key (unique), title, company, location, remote, employment_type, salary_min, salary_max, salary_currency, description, posted_at, first_seen_at, closed_at (null = open; closed when all its links are) |
| `JobSourceLink` | id, job_id, source, board, external_id, url, first_seen_at, last_seen_at, closed_at — unique (source, external_id) |
| `Dashboard` | id, name (unique), keywords (JSON list), include_similar, created_at, last_refreshed_at, filters_json (saved view of the jobs table), last_viewed_at (drives "new since last visit") |
| `DashboardJob` | dashboard_id, job_id, added_at — primary key (dashboard_id, job_id), so no duplicates |
| `MatchScore` | id, job_id (unique: one current score per job), total (0–100 int), priority, semantic, keyword, requirements (components 0–1, null = not computable), explanation_json, resume_version, config_version, job_version (what it was computed from; any change makes it stale, FR-12), scored_at |
| `TailoredResume` | id, job_id, version, content_json, docx_path, pdf_path, coverage_before, coverage_after, provider, model, created_at |
| `Application` | id, job_id (unique; no row = status `new`), status, applied_at, notes, updated_at |
| `SourceRun` | id, dashboard_id, source, board, started_at, finished_at, fetched, matched, skipped, new, updated, closed, reopened, error (null = success), close_skipped_reason |
| `LLMCall` | id, purpose, provider, model, input_tokens, output_tokens, cost_usd, latency_ms, created_at |

Stage 3 decisions behind these tables are in ADRs 0007–0009; the score formula is in ADR 0011. `seniority` is added when a source provides it;
the FR-7 "missed N search-API refreshes" counter is added to `JobSourceLink` in Stage 9.

## 6. API (FastAPI, JSON)
| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness check |
| GET / POST | `/dashboards` | List / create dashboards |
| PATCH / DELETE | `/dashboards/{id}` | Rename, edit keywords/filters / delete (jobs stay) |
| POST | `/dashboards/{id}/viewed` | Mark viewed now (resets the dashboard's `new_jobs` count) |
| POST | `/dashboards/{id}/refresh` | Search all sources for this dashboard's keywords |
| GET | `/jobs?dashboard&priority&min_score&max_score&source&status&remote&posted_after&q&include_closed&sort&page&page_size` | List/filter jobs (default `sort=-posted_at`; `priority`, `source`, `status` repeat; closed jobs hidden unless asked) |
| GET | `/jobs/{id}` | Job detail with score breakdown |
| PATCH | `/jobs/{id}/application` | Update status/notes/applied date (moving to `applied` stamps the date) |
| POST | `/jobs/import` | Manual add: url + description (+ optional dashboard) |
| GET | `/jobs/{id}/tailoring-guide` | Tailoring guide (no LLM) |
| POST | `/jobs/{id}/tailoring-guide/explain` | Optional LLM-written suggestions |
| POST | `/jobs/{id}/tailor` | Auto-tailor: generate a tailored resume |
| POST | `/jobs/{id}/autofill` | Opt-in: open the application form locally and fill it; never submits (Stage 8.5) |
| GET | `/jobs/{id}/resumes` | List tailored versions |
| GET | `/resumes/{id}/download?format=pdf\|docx` | Download a tailored resume |
| POST | `/ingest/run?source=` | Run ingest now |
| GET | `/sources/runs` | Source run history/health |
| POST | `/scores/recompute` | Re-score all jobs |
| GET | `/stats` | Dashboard overview numbers |

**Built in Stage 5** (ADR 0013): `/health`, `/dashboards` (+ `/{id}`, `/refresh`, `/viewed`), `/jobs` (+ `/{id}`, `/application`, `/import`), `/sources/runs`, `/stats`. Responses are Pydantic models; errors are `{"detail": ...}` (404, 409, 422, 503). **Still to build:** `/jobs/{id}/tailoring-guide`, `/tailoring-guide/explain`, `/tailor`, `/resumes` and downloads (Stage 8), `/autofill` (Stage 8.5), `/ingest/run` and `/scores/recompute` (Stage 10; the CLIs cover them until then). The API accepts only `localhost`/`127.0.0.1` hosts and refuses state-changing requests from other origins, so a website you visit can't drive it.

## 7. Non-functional requirements
- **Privacy:** resume and job data stay local; only sent to Claude when `LLM_PROVIDER=claude` (each user
  brings their own API key).
- **Portability:** runs on any supported Mac from a fresh clone; no machine-specific paths; model sizes
  configurable; everything user-specific lives in `.env`, `config.yaml`, and `data/private/`.
- **Cost:** $0 by default.
- **Disk:** raw API cache cleared each session; the database stays small (tens of MB for 10k jobs). The
  Ollama models (~9 GB for `qwen3:14b`) are the largest thing on disk.
- **Performance:** scoring < 1 s/job; tailoring < 90 s/job locally; dashboard list < 300 ms for 5k jobs.
- **Reliability:** scrapers retry with backoff, respect rate limits, cache raw responses.
- **Security:** secrets only in `.env`; scraped HTML sanitized before rendering; no raw SQL string building.
- **Quality:** tests for every adapter (fixtures, no live HTTP), dedupe, scoring, and the fabrication check; ruff clean.

## 8. Configuration
- `.env` — `LLM_PROVIDER`, `OLLAMA_MODEL`, `EMBED_MODEL`, `ANTHROPIC_API_KEY`, and optional free source keys:
  `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `USAJOBS_API_KEY`, `USAJOBS_EMAIL`, `JOOBLE_API_KEY`, `MUSE_API_KEY`.
- **API key workflow.** `.env.example` (committed) lists *every* key above from Stage 0 on, with blank values
  and a comment per key saying what it is for, which stage first needs it, and where to sign up
  (Adzuna: developer.adzuna.com · USAJOBS: developer.usajobs.gov · Jooble: jooble.org/api/about ·
  The Muse: themuse.com/developers · Anthropic: console.anthropic.com). `.env` is copied from it, so the
  skeleton is always there. Claude never invents, reads, or writes key values: when a stage needs a key,
  Claude stops, tells me which key, why, and where to get it, and waits for me to paste it into `.env`.
  A new key added later goes into `.env.example` (and this list) in the same change.
- `config.yaml` — `resume_path`, `database_path` (default `data/private/auto_job.db`), global search defaults, company board lists (Greenhouse/Lever/Ashby/SmartRecruiters/Workable; a shared starter list ships in `data/companies.yaml` and `config.yaml` adds to it), keyword groups (related job-title terms searched together; a starter set ships in `data/keyword_groups.yaml` and `config.yaml` adds to it),
  enabled sources, `scoring` (weights and priority thresholds; a committed `config.example.yaml` shows the shape), `refresh_on_start_after_hours`,
  `closed_job_retention_days`, and N for FR-7 (missed search-API refreshes before a job is closed).
- Dashboards (name + keywords + filter overrides) are stored in the database, because they are created
  and edited from the UI.

## 9. Risks
| Risk | Mitigation |
|---|---|
| An API changes shape or goes offline | Isolated adapters, source health on dashboard, manual add fallback |
| API terms / rate limits (e.g. attribution, request caps) | Follow each API's terms, low frequency, cached responses, descriptive User-Agent |
| Unstructured sources (HN comments, SimplifyJobs markdown/JSON) parse badly | Tolerant parsers, fixtures from real data, skip rows that can't be parsed and log them |
| Same job from many sources floods a dashboard | Cross-source canonical key + unique (dashboard, job) pair |
| Laptop off for long periods | Refresh on session start; jobs close only based on successful fetches, not elapsed days |
| Local LLM hallucination | Schema validation + fabrication check + human review before use |

## 10. Glossary
- **ATS** — Applicant Tracking System; software that parses and filters resumes.
- **Embedding** — a list of numbers representing text meaning; similar texts have similar embeddings.
- **Cosine similarity** — how closely two embeddings point in the same direction (0–1).
- **Idempotency** — running an operation twice has the same effect as running it once.
- **Dedupe** — merging duplicate records of the same job.
- **Adapter** — a module that converts one source's format into the app's common format.
- **Migration** — a versioned, reversible change to the database schema.
- **ADR** — Architecture Decision Record; a short doc explaining a design decision and why.
- **Prompt injection** — untrusted text (e.g. a job description) trying to give the LLM instructions.
- **Dashboard** — a saved keyword search and the jobs it has found.
- **Priority** — High / Medium / Low bucket derived from the match score.
- **Career inventory** — the master resume as a complete record of everything true about the user, longer than
  any one resume; tailored resumes are selections from it.
- **Knockout question** — an application-form question (e.g. work authorization, location, years of
  experience) whose answer can automatically reject a candidate.

---

# Part 2 — Roadmap

## How to work each stage
1. Start a fresh Claude Code session, paste the stage's prompt, and work in **plan mode** first.
2. Implement → tests → `/code-review` → fix → update CLAUDE.md "Current stage" → write an ADR if a decision was made.
3. Commit on a branch `stage-N-name`, open a PR (once GitHub exists), merge.
4. Only move on when every "Done when" item is true. Big stages can be split into sub-steps (e.g. 4a/4b).

Each stage lists: **Learn** (concepts) · **Prompt** (paste into Claude Code) · **Done when** (acceptance criteria).

## Stage 0 — Setup
- **Learn:** project structure, tooling, version control.
- **Prompt:** "Stage 0 of spec.md. Set up the project without writing any feature code: install `uv`; pull
  the Ollama models `qwen3:14b` and `nomic-embed-text`; create `.gitignore` (`.env`, `data/private/`,
  `generated/`, `data/cache/`, `*.db`, `.venv`, `node_modules`, `.next`, `__pycache__`), `.env.example` with every
  key from spec §8 (blank values, one comment per key: purpose, stage, sign-up link) and copy it to `.env`, `README.md`,
  `data/master_resume.example.yaml`, and ADRs 0001–0004 in `docs/adr/` (record decisions; Python + Next.js;
  local-first LLM with optional Claude; no auto-apply). Scaffold `codebase/backend/` with uv (fastapi, sqlmodel,
  alembic, httpx, pydantic, pyyaml; dev: pytest, ruff) with only `GET /health`, and `codebase/frontend/` with
  create-next-app (TypeScript, Tailwind, App Router, ESLint). The project agents (`.claude/agents/`) and
  skills (`.claude/skills/`) already exist — review them and fix any paths or commands that don't match the
  scaffold. Add `.claude/settings.json` allowing safe dev commands and
  denying reads of `.env` and `data/private/**`. `git init` and commit. Last: install `gh`, have me log in,
  and create a private GitHub repo — confirm with me before pushing."
- **Done when:** `/health` returns ok; the Next.js default page loads; `ollama list` shows both models;
  agents and skills appear in Claude Code; the repo is on GitHub (private).

## Stage 1 — Master resume
- **Learn:** schema design, validation, config vs data.
- **Prompt:** "Stage 1 of spec.md. Read spec FR-1 and FR-2. In `codebase/backend/app/resume/`, define
  Pydantic models for the master resume (contact, summary, education, experience, projects, skills,
  certifications) matching `data/master_resume.example.yaml`, and a `load_resume(path)` loader that reads
  YAML and returns a validated `MasterResume`. Validation errors must name the exact field and entry
  (e.g. `experience[1].dates`) and say how to fix it. Dates stay human-readable ("Jun 2022 – Present") but must
  parse to start/end months, because later stages compute years of experience from them. Add
  `uv run python -m app.resume check [path]` (default `data/private/master_resume.yaml`) that prints a short
  summary on success or the errors on failure, and hints to copy the example file if none exists. The path
  comes from config, never hardcoded. No length limits on any list — the master resume is a career
  inventory (FR-1). Test with fixtures only (valid example, missing field, bad date, wrong
  types, unknown key); never read `data/private/` in tests. Explain schema design and the difference between
  config and data, and write an ADR for the resume schema and date format."
- **Done when:** the example file and my real resume both pass `check`; each invalid fixture gives a clear,
  field-specific error; tests pass; nothing personal is committed.

## Stage 2 — First job sources (Greenhouse, Lever, Ashby)
- **Learn:** adapter pattern, HTTP clients, normalization, test fixtures.
- **Prompt:** "Stage 2 of spec.md. Read spec §4.2. Define `RawJob`, `Job` (Pydantic, not DB yet) and a
  `JobSource` protocol. Implement adapters for the Greenhouse, Lever, and Ashby public job-board APIs using
  httpx with timeouts, retries with backoff, and a polite rate limit. Company board tokens come from
  `config.yaml`. Add `uv run python -m app.ingest --dry-run --keyword "<kw>"` that prints normalized jobs as a
  table. These boards have no search API, so fetch everything per company and filter locally by keyword and my
  search defaults (locations, remote, max posting age). Save real API responses as test fixtures and test
  `normalize()` against them — no live HTTP in tests. Explain the adapter pattern and why normalization matters."
- **Done when:** the dry run shows correct jobs from ≥5 companies; adapter tests pass; one failing company
  doesn't crash the run.

## Stage 3 — Persistence & dedupe
- **Learn:** relational modeling, migrations, idempotency, upserts.
- **Prompt:** "Stage 3 of spec.md. Read spec FR-5a to FR-8 and §5. Add SQLModel tables Job, JobSourceLink,
  Dashboard, DashboardJob, SourceRun with SQLite and Alembic migrations. A dashboard is a saved keyword
  search (FR-5a): one or more keywords (the create CLI takes them comma-separated) and an `include_similar`
  flag (default on) that decides whether keyword groups expand the search; replace `--no-expand` with
  `--include-similar/--exact`. Add a CLI to create one and `uv run python -m app.ingest --dashboard <name>` to refresh it. Make
  ingest idempotent: upsert on (source, external_id), cross-source dedupe via a normalized canonical key,
  unique (dashboard, job) pairs, update last_seen_at, and close jobs using the FR-7 rule (successful fetches,
  not elapsed days). Record a SourceRun per source. The database lives at `data/private/auto_job.db`.
  Write tests proving that refreshing a dashboard twice creates no duplicate jobs or dashboard entries,
  that a job matching two dashboards is stored once, and that a week with no refreshes closes nothing. Use the backend-architect agent to review the schema
  first, and write an ADR for SQLite, the dedupe key, and the dashboard model."
- **Done when:** refreshing a dashboard twice gives the same row counts; duplicates across boards merge; a job
  can appear in two dashboards as one row; a failed fetch or a long gap closes no jobs; migrations upgrade and
  downgrade cleanly.

## Stage 4 — Match scoring
Sub-steps: **4a** keywords + requirements · **4b** embeddings · **4c** evaluation & tuning.
- **Learn:** feature engineering, embeddings, cosine similarity, evaluation sets.
- **Prompt:** "Stage 4a of spec.md. Read spec §4.3. Build `codebase/backend/app/scoring/`: extract required and
  nice-to-have skills from a job description (rule-based first: a curated skills dictionary + section
  detection), compute keyword coverage against my master resume, and hard-requirement checks (years, degree,
  location/remote, work authorization, seniority). Store a MatchScore with components, a readable
  explanation, and a High/Medium/Low priority from config thresholds. Score new jobs after ingest. Tests for
  each component and the priority boundaries.
  Stage 4b: add semantic similarity with `nomic-embed-text` via Ollama behind an `embed()` function; cache
  embeddings. Stage 4c: help me hand-label ~30 jobs, then write a script reporting how well the scores rank
  them, and tune the weights in config. Write an ADR for the formula."
- **Done when:** every job has a score, explanation, and priority; labeled "good" jobs mostly rank above "bad"
  ones; recompute works.
- **Follow-up (semantic title matching, optional):** with embeddings in place, "Include similar listings" could
  also match titles whose embedding is close to a keyword's (a similarity cutoff, e.g. 0.8), catching related
  titles nobody listed. Only if the Stage 7 keyword expansion proves not enough; thresholds tuned on the 4c labels.

## Stage 5 — API
- **Learn:** REST design, pagination, OpenAPI, API contracts.
- **Prompt:** "Stage 5 of spec.md. Read spec §6. Implement FastAPI routers for dashboards (list, create,
  edit, delete, refresh), the jobs list (filter by dashboard and priority, other filters, sort defaulting to
  newest posted first, pagination, search), job detail with score breakdown, PATCH application status, stats,
  source runs, and manual job add. Pydantic response models only — never return ORM objects directly. Add CORS
  for localhost:3000. Tests with FastAPI TestClient. Show me the OpenAPI docs at /docs and explain the contract."
- **Done when:** all endpoints tested; /docs complete; the list endpoint responds in < 300 ms with 5k fake jobs.
- **Status: done** (PR #6, ADR 0013). The list takes about 10–20 ms with 5k jobs. Stage 6 notes: types come from `/openapi.json`; dashboards carry `filters` and `new_jobs`, so apply a dashboard's saved filters when it opens and call `POST /dashboards/{id}/viewed` then; the list omits the description (use `GET /jobs/{id}`); render links with `rel="noopener noreferrer"` and check for `http(s)` first.

## Stage 6 — Dashboard
- **Learn:** frontend/backend boundary, generated types, server vs client components, UX states.
- **Before the prompt:** sketch the screens in Excalidraw (dashboard view, job detail with tailoring guide,
  create dashboard, optional stats) and save the PNGs + `.excalidraw` files to `docs/design/`.
- **Prompt:** "Stage 6 of spec.md. Read spec §4.5 and the sketches in `docs/design/`. Use the
  frontend-designer agent and build from the sketches. Generate TS types from the
  backend OpenAPI schema (`npm run gen:api` via openapi-typescript). Build: a dashboard switcher (create,
  rename, refresh, delete; job counts; an 'All jobs' view), a create/edit form with one comma-separated
  keywords box and an 'Include similar listings' toggle (FR-5a), a jobs table per dashboard (title, company,
  location, sources, posted, score, priority badge, status dropdown, 'Open listing' link opening the original
  URL in a new tab) sorted newest first by default, a priority filter (High/Medium/Low) plus other filters
  and sorting synced to the URL, a job detail page with the description rendered as plain text (it can contain literal `<script>` text;
  never `dangerouslySetInnerHTML` or raw-HTML markdown) and score breakdown, and a
  stats overview page. Handle loading, empty, and error states; keyboard accessible; light/dark. Explain the
  data flow from database to UI."
- **Done when:** I can create two dashboards, browse each newest-first, filter by priority, open listings,
  and change status end to end, with no job shown twice in a dashboard.
- **Status: done** (PR #7, ADR 0014). Verified against the real database: two dashboards created, newest-first order, priority filter, Open listing (`http(s)` only, `noopener noreferrer`), status change end to end, and no duplicate jobs. The Next server binds to 127.0.0.1 and refuses other hosts, because it renders the API's data for whoever asks. Rows show sources instead of the sketch's description snippet, since `JobSummary` has no text (see the polish list). Stage 7 notes: `npm run gen:api` after any API change.

## Stage 7 — LLM provider layer
- **Learn:** interfaces / dependency inversion, structured output, timeouts, observability.
- **Prompt:** "Stage 7 of spec.md. Read spec §4.6. Create `codebase/backend/app/llm/` with an `LLMProvider` protocol
  (`generate_json`, `embed`), an `OllamaProvider` (model from config, JSON mode, timeout, retries), and a
  stubbed `ClaudeProvider`, chosen by `LLM_PROVIDER`. Log each call to an LLMCall table (latency, tokens).
  Move the Stage 4b embeddings behind this interface. Tests use a FakeProvider. Explain dependency inversion
  using this code."
- **Done when:** switching provider needs only an env change; tests run without Ollama.
- **Follow-up (job-type classifier):** rules decide job type from the title and the source's field (Stage 2);
  jobs they can't decide (`employment_type = None`, assumed full-time) are sent to the already-installed
  `qwen3:14b` through `LLMProvider` — a *cascade*: cheap rules first, the LLM only where they fail. Only
  keyword-matched jobs, one call each, result cached on the job so it's never asked twice. No new model download.
- **Follow-up (similar listings via LLM):** when a dashboard's "Include similar listings" toggle is on (FR-5a,
  Stage 3), also match related roles suggested by `qwen3:14b` on top of the keyword groups (e.g. software
  engineer → backend, frontend, full-stack, platform engineer). No new setting: the same toggle just finds more.
  One LLM call per *keyword*, not per job; the list is cached, shown to the user, and editable, so odd
  suggestions can be removed.

## Stage 8 — Resume tailoring
Sub-steps: **8a** tailoring guide (no LLM) · **8b** auto-tailor generation + validation · **8c** fabrication
check · **8d** rendering · **8e** dashboard integration.
- **Learn:** deriving advice from data, prompt design, prompt-injection defense, validation, document generation.
- **Prompt (8a):** "Stage 8a of spec.md. Read spec FR-13b and FR-13c. Build the tailoring guide from the score
  explanation and master resume — matched keywords and where they appear, wording differences to align,
  most relevant bullets/projects to move up, suggested skills order, and missing required keywords shown as
  gaps (never as things to add). Add `GET /jobs/{id}/tailoring-guide` and show it on the job detail page.
  Then add the optional 'Explain more' LLM suggestions with the job description delimited as untrusted input.
  Tests for the guide on fixture jobs."
- **Prompt (8b–8e):** "Stage 8b of spec.md. Read spec §4.4. Build auto-tailoring in `codebase/backend/app/tailoring/`: a prompt that treats the job
  description as untrusted data (clearly delimited, never instructions) and asks for JSON (summary, per-role
  selected/reordered/rephrased bullets, skills), validated by Pydantic. Implement the fabrication check
  (every skill/employer/title/date/number must trace to the master resume) and reject violations. Render
  ATS-friendly DOCX (python-docx) and PDF. Add the FR-18a ATS check: extract text from the rendered files,
  verify it round-trips, and report exact-phrase keyword coverage and hard-requirement flags, reusing the
  Stage 4 keyword and requirement logic. Compute keyword coverage before/after. Version each result. Add
  POST /jobs/{id}/tailor and a dashboard button with progress state, diff view, and downloads. Use the
  tailoring-prompt-change skill to evaluate on 10 fixture jobs. Use the ats-resume-reviewer agent on sample outputs and run the security-analyst agent on this stage."
- **Done when:** every job shows a useful tailoring guide; tailored PDFs pass a manual ATS check
  (copy-pasted text is clean); the automated ATS check passes on the 10 fixtures; zero fabrication on the
  10 fixtures; keyword coverage improves.

## Stage 8.5 — Auto-fill application (opt-in)
Not built before Stage 8: it needs the dashboard (Stage 6) and the tailored resume files (Stage 8).
- **Learn:** browser automation, human-in-the-loop design, least privilege, form-field mapping.
- **Prompt:** "Stage 8.5 of spec.md. Read spec FR-24a/24b and ADR 0010. Build `codebase/backend/app/autofill/`
  and an 'Auto-fill application' button on the job detail page. Map Greenhouse/Lever/Ashby form fields to the
  master resume, `application_info` and the tailored resume file; open a visible local browser (Playwright),
  fill, and stop before Submit. Unknown or sensitive fields stay blank and are listed. No login, no CAPTCHA
  handling, no submit click, enforced in code and tested on saved form fixtures (no live HTTP). Add
  POST /jobs/{id}/autofill, a log of each use, and docs. Run the security-analyst agent on this stage."
- **Done when:** the button fills a fixture form of each ATS with correct values; nothing is ever submitted
  (a test asserts no submit click); blank-and-listed works for unknown fields; security review has no high findings.

## Stage 9 — More sources
Sub-steps: **9a** SmartRecruiters + Workable · **9b** search APIs (Adzuna, USAJOBS, The Muse, Jooble) ·
**9c** remote feeds (Remotive, Remote OK, Himalayas, Arbeitnow) · **9d** community lists (SimplifyJobs,
HN "Who's Hiring") · **9e** manual add UI.
- **Learn:** resilience, rate limiting, API keys and terms of use, parsing semi-structured data.
- **Prompt:** "Stage 9 of spec.md. Read spec FR-4. Use the add-job-source skill for each source in the
  current sub-step. Before 9b, check the key placeholders are in `.env.example`/`.env`, then ask me to sign up
  for the Adzuna, USAJOBS, Jooble, and The Muse keys and wait until I've pasted them into `.env` (spec §8).
  Respect each API's terms (rate limits, attribution, User-Agent); keys come from `.env`
  and a missing key skips that source with a clear message. Search APIs get the dashboard keyword in the
  query; feeds and community lists are filtered locally. For HN and SimplifyJobs, write tolerant parsers
  and log rows that can't be parsed. Each source gets fixtures, tests, and cross-source dedupe
  verification. 9e: a manual-add form (paste URL + description, pick a dashboard). Show per-source health
  on the dashboard."
- **Done when:** each source works independently; a broken source or missing key shows as unhealthy/skipped
  without breaking others; refreshing a dashboard across all sources adds no duplicates.

## Stage 10 — Session refresh, retention & source health
- **Learn:** application lifecycle (startup hooks), background tasks, locking, retention policies, observability.
- **Prompt:** "Stage 10 of spec.md. Read spec FR-7, FR-8a, and §4.7. On backend startup: delete the previous
  session's raw cache in `data/cache/`, then refresh in the background every dashboard whose last refresh is
  older than `refresh_on_start_after_hours`, and score the new jobs. Prevent overlapping refreshes (a simple
  lock). Prune closed jobs past `closed_job_retention_days` unless saved, applied, or tailored. Dashboard:
  per-source last run, success/failure, new jobs per run, a 'Refreshing…' indicator, and a 'Refresh now'
  button. Optional macOS notification when a new job is High priority. Write an ADR comparing refresh-per-
  session with an always-on background scheduler (e.g. APScheduler, launchd) and why we chose it."
- **Done when:** starting the app after days off refreshes only the stale dashboards, clears the old cache,
  closes no jobs incorrectly, and shows correct run logs; a second start within the window skips the refresh.

## Stage 11 — Claude provider & cost tracking
- **Learn:** API integration, cost control, A/B comparison.
- **Prompt:** "Stage 11 of spec.md. Use the claude-api skill. First ask me to create an `ANTHROPIC_API_KEY` at
  console.anthropic.com and paste it into `.env` (placeholder already there). Implement ClaudeProvider with the Anthropic
  Python SDK (key from .env), structured JSON output, retries, and per-call token + cost logging. The
  dashboard shows spend. Add a compare mode that tailors one job with both providers side by side."
- **Done when:** I can switch providers and see costs; the compare view works.

## Stage 12 — Onboarding for other users
- **Learn:** product thinking, configuration design, portability.
- **Prompt:** "Stage 12 of spec.md. Read spec §3 and FR-2a to FR-2d. Build resume import (PDF/DOCX → YAML via
  text extraction + LLM structuring, then a review/edit screen) and the build-from-scratch Profile page
  (free-form notes → draft YAML, sharing the same review screen), a first-run wizard (prerequisite check,
  RAM-based model recommendation, search preferences), and a settings page. Add `scripts/setup.sh` (checks or
  installs uv, installs Node deps, pulls the recommended Ollama models, creates `.env` and `config.yaml` from
  the examples). Audit the codebase for anything hardcoded to me or my machine."
- **Done when:** a friend on a different Mac goes from a fresh clone to scored jobs using only the README and wizard.

## Stage 13 — Hardening & polish
- **Learn:** security review, CI, documentation.
- **Prompt:** "Stage 13 of spec.md. Run the security-check skill and the security-analyst agent over the whole
  project and fix the findings. Write a README with setup steps, an architecture diagram, and screenshots.
  Add GitHub Actions CI running ruff, pytest, and frontend lint/typecheck."
- **Done when:** CI is green; no high-severity security findings.

## Stage 14 — Containerize & distribute
- **Learn:** Docker images, compose, volumes, host networking, releases.
- **Prompt:** "Stage 14 of spec.md. Add Dockerfiles for the backend and frontend and a docker-compose.yml.
  Ollama stays on the host (Docker on Mac can't use the Apple GPU) — connect via host.docker.internal. Persist
  the SQLite DB and data/private in volumes. One-command start: `docker compose up`. Update the README with
  both Docker and native setup, make the repo shareable (public or invite collaborators), and tag a v1.0
  release on GitHub. Write an ADR on the packaging choice."
- **Done when:** a fresh Mac with only Docker + Ollama runs the app with `docker compose up`.

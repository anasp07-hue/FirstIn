# 0005. Master resume schema and date format

Date: 2026-09-27
Status: Accepted

## Context
Every later stage reads the master resume: scoring compares it with job descriptions, tailoring selects
and rephrases from it, and the fabrication check treats it as the only source of truth. It is written by
hand in YAML, so it must stay pleasant to edit, yet be strict enough that mistakes are caught early with a
message the user can act on. Later stages also need years of experience, so dates must be machine-usable.
Other people will use the app, so the file's location can't be hardcoded.

## Decision
- The resume is YAML validated by Pydantic models in `codebase/backend/app/resume/`. Only `contact.name`
  and `contact.email` are required overall; each experience/education entry needs its core fields and dates.
  `experience` is optional so students and career-changers with only projects can use the app.
- Unknown keys are rejected (`extra="forbid"`), and values are not silently converted (an unquoted number
  where text is expected is an error). No list has a length limit: the file is a career inventory (FR-1).
- Dates stay human-readable strings (`"Jun 2022 – Present"`, `"2018 – 2022"`, `"May 2023"`) and are parsed
  into `DateRange(raw, start, end)` at month precision. `end=None` means ongoing (Present/Current/Now).
  A year-only start means January, a year-only end December. `raw` is kept and is what gets rendered and
  serialized, so the resume is never reworded by our formatting. Start must not be after end; future dates
  are allowed (expected graduation).
- Validation reports every error at once, each as a location like `experience[1].dates` plus a fix hint.
- The resume path comes from `config.yaml` at the repo root (`resume_path`, default
  `data/private/master_resume.yaml`). Relative paths resolve against the repo root. `config.yaml` is
  gitignored because it will hold personal settings; `config.example.yaml` is committed, and built-in
  defaults apply when `config.yaml` is missing.

## Alternatives considered
- Separate `start:` / `end:` keys (e.g. `2022-06`) — no parser needed, but noisier to write and we would
  have to invent a display format, changing how the user's dates read.
- JSON Schema instead of Pydantic — language-neutral, but a second system alongside the Pydantic models the
  API already uses, with weaker error messages.
- pydantic-settings / environment variables for the path — more flexible, but more machinery than one
  setting needs now. Can be added for Docker (Stage 15).
- Permissive schema (ignore unknown keys) — easier to extend, but typos would silently drop data.

## Consequences
Later stages get reliable month arithmetic and a trusted, typed resume. We maintain a small date parser,
and year-only dates lose month precision. Adding a resume field requires a schema change. Known gap: PyYAML
keeps the last value of a duplicated key without warning; a custom loader could catch this later.

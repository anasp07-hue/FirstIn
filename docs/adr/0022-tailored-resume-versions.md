# 0022. Tailored resume versions, endpoints and the Tailor button

Date: 2026-10-12
Status: Accepted (Stage 8e)

## Context
Stages 8b to 8d produce a tailored resume, check it and render it, but only from the command
line, and nothing is kept. FR-14 asks for tailoring from the dashboard, FR-18 for a diff of
changed bullets, and FR-19 for every version to be kept. Local tailoring takes 30–90 s and uses
the same model as Explain more.

## Decision
- **A `TailoredResume` row per successful run** (migration 0008), numbered per job (unique
  `job_id, version`), deleted with its job. A rejected run (bad structure, or steered by the
  listing) saves nothing; the response says why.
- **The row stores what's needed to show it later, even after the master changes:**
  - the tailored resume and `origin`;
  - the piece-by-piece changes (`changes.py`: kept / reworded / put back / left out, with the
    before and after text and why anything was put back);
  - the violations and the ATS report;
  - coverage, the model, and the master's digest (`resume_version`). The digest lets the page
    say "made from an older version of your resume".
- **Files** go to `generated/job-<id>/v<N>-<random>.pdf|docx` (`generated_path` in config,
  gitignored, folders 0700, files created exclusively with mode 0600).
  - The random part means a leftover file (from a crash, an old database or a reused job id)
    can never block a later run.
  - `_save` writes the files and the row together, or neither: files written so far are removed
    if anything fails.
  - A clash on the version number (the CLI and the dashboard tailoring the same job at once) is
    retried with the next number.
- **One service, two callers.** `tailor_job()` is used by both `POST /jobs/{id}/tailor` and
  `python -m app.tailoring tailor`, so they behave the same. No database session is open while
  the model works (ADR 0015).
- **Endpoints** (spec §6):
  - `POST /jobs/{id}/tailor`: returns the new version, or `resume: null` and `problems`.
  - `GET /jobs/{id}/resumes`: summaries, newest first.
  - `GET /resumes/{id}`: one version in full.
  - `GET /resumes/{id}/download?format=pdf|docx`: the FR-17 file name.
- **One model at a time.** Tailoring and Explain more share one non-blocking lock
  (`deps.model_lock`): a second request gets 409 instead of queueing minutes of work. The CLI is
  a separate process, so the version retry covers it instead.
- **Downloads are found by id.** The path comes from the database row, never from the request.
  It is resolved and must sit inside `generated_path`; a symlink pointing outside is refused.
  `format` is checked against a pattern.
- **"Made from your current resume"** compares the row's digest with the master's, computed from
  the resume file alone (cheap; not the whole scoring context).
- **The job page** gets a "Tailored resume" section under the guide: Tailor resume / Tailor
  again with progress, a version picker, downloads, the ATS check, the listing's wording and what
  changed. The structure was approved from a mockup first. Model and listing text are React
  text only.

## Alternatives considered
- **Save rejected runs as failed versions.** That gives a fuller history, but adds versions
  with no files to every list, and the eval already records rejections.
- **Overwrite one row per job** (like `MatchScore`). Simpler, but FR-19 asks for every version.
- **Name files by version alone (`v3.pdf`).** Readable, but one leftover file blocks that job
  for good (found by both reviews).
- **A background job with polling** for the 30–90 s call. That's more moving parts; a single
  local user waits on one request, and the button shows progress.

## Consequences
- Deleting a job removes its rows but not its folder. Stage 10's retention must delete
  `generated/job-<id>/` with the job. FR-32 already keeps tailored jobs from being pruned.
- The job page fetches the latest version after the list (a second request).
- Tailoring quality is unchanged (ADR 0020): selection and order, nearly verbatim bullets, and
  the master's summary.

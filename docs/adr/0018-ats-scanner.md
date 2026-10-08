# 0018. ATS scanner: a rules-only PDF parser, one saved scan per job, onboarding moves to Stage 13

Date: 2026-10-08
Status: Proposed (built in Stage 12; finalised at the end of 12b)

## Context
The match score (ADR 0011) and the tailoring guide (ADR 0017) compare the **master resume YAML** with a
listing. What an employer receives is a **PDF**, and an applicant tracking system (ATS) first turns that
PDF into plain text. A layout that looks fine can parse badly:
- two columns read across instead of down;
- contact details sit in the page header, which some parsers drop;
- icon fonts extract as `(cid:12)`;
- a scanned PDF has no text at all.

Jobscan-style tools show this, but they are paid and upload the resume to a third party. The roadmap
had onboarding as Stage 12. The user replaced it with an ATS scanner and asked to keep onboarding as
its own later stage.

There is no single ATS. Workday, Greenhouse, Lever and iCIMS each parse differently, and most don't
reject on a match percentage: recruiters search and filter the parsed text. Any "match rate" is a
heuristic.

## Decision
- **Roadmap.** Stage 12 is the ATS scanner (12a parser, saved resume PDF and the sidebar page; 12b
  "Compare with ATS" on the job detail page and the saved scan). Onboarding moves to Stage 13, hardening
  to 14 and Docker to 15. The scanner needs Stage 8's tailored PDFs and its FR-18a extraction, so it
  can't come earlier.
- **One parser, in `app/ats/`.** Stage 8d's FR-18a round-trip check and the scanner share the same text
  extraction, so the tailoring ATS check and the scanner can't disagree. Stage 13's resume import reuses
  it too.
- **PDF library: `pdfplumber`** (MIT, on top of `pdfminer.six`), to be confirmed in 12a planning. It
  gives per-character positions and font names, which the warnings need: columns from word x-positions,
  header/footer zones from y-positions, garbled glyphs from font names and `(cid:…)`. It also finds
  tables and images.
- **Rules only, no LLM.** The scan reuses scoring's `extract_skills`, `split_tiers` and the requirement
  checks, and the guide's `forms_in` for exact wording. It is free and fast, the same input always gives
  the same result, and there is no prompt to inject into.
- **Match rate is labelled a heuristic.** The weights in `config.yaml` (`ats:`) cover required-skill
  coverage, nice-to-have coverage, the title appearing, and the parse checks. They are provisional and
  untuned. The page says how it differs from the match score.
- **Gaps stay gaps.** A missing skill is never worded as something to add. The exception is a skill in
  the master resume YAML but not in the PDF, which the scan points out because adding it would still be
  true.
- **Saved resume PDF.** It is uploaded once to `data/private/resume.pdf` and can be replaced. Uploads
  are checked by content (`%PDF-` header and a successful open), limited to 5 MB and 10 pages, and
  parsed with a time limit. The PDF is never sent anywhere. The YAML stays the source of truth for
  scoring and tailoring.
- **One saved scan per job (`AtsScan`, `job_id` unique).** A new scan replaces the old one, an upsert
  like `MatchScore`. It stores the result JSON (a few KB), never the PDF.
  - Freshness is `pdf_sha256` + `job_version` + `config_version`, the same idea as `is_current`. A
    changed PDF, listing or config marks the scan out of date.
  - The scan is deleted with its job. It does not protect a closed job from retention pruning.
- **Optional one-off check against Textkernel** (12a), a commercial parser that many ATSs license.
  - A manual CLI (`python -m app.ats calibrate`) sends the fixture PDFs to Textkernel's resume parser and
    writes a side-by-side report to `data/private/`. Only fixture PDFs are sent, unless the user names one.
  - It shows the credits it will use and asks first. Without `TEXTKERNEL_ACCOUNT_ID` /
    `TEXTKERNEL_SERVICE_KEY` it is skipped, and tests never call it.
  - Its output is used once, to fix our parser. Nothing at runtime depends on it.
- **Sidebar scans aren't saved.** They have no listing to attach to. A listing from elsewhere goes in
  through manual add (FR-4a) and is compared from its job page, so the scanner page needs no "paste a
  job description" box.

## Alternatives considered
- **Recompute on every view, store nothing** (like the tailoring guide). Simpler, with no migration.
  But then nothing would show when the job page loads, and there would be no record of which PDF the
  numbers came from. A few KB per job is cheap.
- **Keep every scan as history.** It would show the match rate rising as the user edits, but the table
  grows without bound for a small benefit. The latest scan plus its "out of date" marker covers the
  real need.
- **`pypdf`.** It is simpler but gives text without positions, so it can't detect columns or
  header-only contact details.
- **PyMuPDF.** It is fast and accurate, but AGPL-licensed, which is awkward for a repo others clone.
- **A commercial parser API at runtime (Textkernel, Affinda).** Its results would be closer to a real
  vendor's. But it costs money after a trial, every user would need a key, and it sends the resume off
  the machine (spec §7 Privacy). Jobscan and similar tools have no public API. Textkernel is used only
  for the one-off check above.
- **An LLM-written verdict.** Slow, non-deterministic, and it could suggest adding skills the user lacks.
  "Explain more" for the scan can come later under ADR 0017's rules if the rules-only report feels thin.
- **Drop onboarding.** CLAUDE.md's "Built for others too" and the Docker stage depend on it.

## Consequences
- Users see what a parser makes of the file they actually send, for free and offline.
- Two numbers now describe fit: the match score (you vs the job) and the match rate (this PDF vs the
  job). The UI has to keep them clearly apart.
- Heuristics will misfire on unusual layouts (a single-column PDF with a wide sidebar heading can look
  like two columns). Warnings explain their reason so the user can judge.
- Uploading files is a new attack surface: a malformed or very large PDF. The size, page and time limits
  and the security review in 12b cover it.
- Stage 8d must put its extraction in `app/ats/`. Revisit the library if `pdfplumber` is too slow on
  10-page PDFs or misreads common resume templates.

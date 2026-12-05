# 0010. Opt-in form auto-fill that never submits

Date: 2026-10-01
Status: Dropped 2026-12-05, never built: auto-job became a personal tool and Stage 8.5 was cut. The never-submit rule ([0004](0004-never-auto-apply.md)) stands; no form auto-fill. (Was: Accepted, amends 0004.)

## Context
ADR 0004 says auto-job never applies for the user. Retyping the same contact details, work authorization and
resume into every application form is the most tedious part of applying, and the data is already in the
master resume. The risks in 0004 (spam, inaccurate submissions, site terms, banned accounts) come from
*submitting* automatically and from acting on login-walled sites, not from filling a form the user is looking at.

## Decision
- Add an optional **Auto-fill application** button per job (spec FR-24b, built in Stage 8.5, not before).
  The default stays manual; nothing fills unless the user clicks.
- It fills **public** application forms only (Greenhouse, Lever, Ashby), in a visible local browser window,
  using data already in the system: master resume, `application_info` (FR-1a) and the job's tailored resume file.
- It **never clicks Submit**, never logs in, never handles CAPTCHAs or bot checks. A test asserts no submit click.
- It never invents answers. Fields with no data (and sensitive ones such as demographics unless the user
  stored an answer) stay blank and are listed for the user.
- Each use is logged. The security-analyst agent reviews the stage before merge.
- The rest of 0004 stands: no scraping login-walled sites, no submitting, tailored resumes stay truthful.

## Alternatives considered
- **Assisted copy-paste pack** (copy buttons, no browser control): safest and simplest, but still manual retyping per field. Could be a fallback for sites we can't fill.
- **Full auto-submit:** rejected, same reasons as 0004; it also cannot be shared safely with other users.
- **No auto-fill:** keeps the boundary simplest but leaves the biggest chore in place.

## Consequences
Faster applications with a human still deciding and submitting. New dependency (browser automation) and a
form-field mapping per ATS that will break when forms change, so it is fixture-tested and degrades to
"left blank, listed". Candidate facts need a home: the optional `application_info` block in the master
resume, which scoring (Stage 4a) also reads.

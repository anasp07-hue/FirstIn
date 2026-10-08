# 0017. Tailoring guide: recomputed by rules, keyword-ranked bullets, unsaved LLM suggestions

Date: 2026-10-07
Status: Accepted

## Context
FR-13b asks for a free tailoring guide on every scored job, built without an LLM. It covers:
- the listing's skills you have, and where they appear in your resume;
- wording differences;
- bullets and projects to move up;
- a skills order;
- gaps.

FR-13c adds optional LLM suggestions under the untrusted-input rules (FR-20).

The stored score explanation (`MatchScore.explanation_json`) keeps only canonical skill names. It
doesn't record *where* in the resume a skill appears, or *how* each side words it ("JS" vs
"JavaScript"). Resumes change between rescores. Local generation takes 10–30 s.

## Decision
- **Computed on each request, not stored.** A pure `build_guide(description, resume, matcher)`
  (`app/tailoring/guide.py`) reruns scoring's `extract_skills` and `split_tiers` on the listing.
  It doesn't read `explanation_json`.
  - It takes milliseconds and always reflects the current resume.
  - The response carries `score_current` (None / False / True) from `is_current` in
    `app/scoring/service.py`, the same rule the scorer uses to decide what to redo: the resume,
    config and job versions, and no missing semantic part while embeddings are available. The page
    then says when the score panel is out of date and offers a Rescore button
    (`POST /scores/recompute`, built early for this; the same button is always in the sidebar).
- **Resume pieces with stable ids.** `app/resume/units.py` lists the resume as pieces: `summary`,
  `E1` (a role's title), `E1.2` (its second bullet), `P1`, `P1.1`, `skills.<category>`, `C1`.
  `resume_skills` (scoring) is now the union over these pieces, so scoring and the guide can't
  disagree; a test checks that they don't. The ids also go into the LLM prompt and come back as
  citations.
- **Wording differences.** `Skill.forms_in` returns the matched text as written. A difference is
  reported when none of the listing's forms of a skill appear in the resume, ignoring case. The
  listing's most frequent form is the wording to use.
- **Ranking by keyword overlap.** Relevance = 2 × required skills + 1 × nice-to-have skills in the
  piece.
  - Bullets are ranked within each role. Roles keep their resume order, newest first, which ATSs
    and recruiters expect.
  - Projects are ranked as a whole (name and bullets).
  - Pieces scoring zero are left out. Ties keep resume order. At most 5 per role and 5 projects.
- **Skills order.** Within each category, a stable sort puts required skills first, then
  nice-to-have, then the rest unchanged. Categories keep their order.
- **Gaps** are the missing required skills. They appear in no other part of the guide and are
  worded neutrally in the UI, never as something to add.
- **Explain more** is `POST /jobs/{id}/tailoring-guide/explain`:
  - one `generate_json` call (purpose `tailoring_explain`), one at a time (409 otherwise);
  - not stored; each call is still logged in `llm_call`.
  - **Prompt.** The trusted system prompt holds the rules. The user prompt has three fenced blocks:
    `<resume>` (lines prefixed with their ids), `<analysis>` (matched skills, wording, top ids) and
    `<job_posting>`. The posting is trimmed to its non-ignored sections, its description capped at
    4,000 characters and its title, company and location at 200/120/120: an over-long prompt makes
    Ollama drop its start, system prompt first.
  - **Resume cut.** Over 6,000 characters, the oldest roles' lines go first, then projects; the
    summary, skills and certifications always stay. Only ids the model was shown can be named in
    `<analysis>` or cited in a reply.
  - **Fence.** `fenced()` now escapes (the `<` of anything shaped like the tag becomes `‹`) instead
    of deleting: deleting `</job_posting>` from `</job_post</job_posting>ing>` rebuilt a closing
    tag. This also covers the Stage 7 job-type prompt.
  - **Gaps are not sent**: naming a skill to avoid tends to make the model mention it.
  - **Post-check in code.** It drops any suggestion that names a dictionary skill the resume
    doesn't show (aliases included), contains a URL, email address or bare domain, or is empty or over 400
    characters. It keeps at most 5, and resolves cited ids to the real resume text, so the UI
    quotes the resume, not the model.
  - It's a POST although it changes nothing. The API refuses state-changing requests from other
    origins, so a website you visit can't make your machine run the model.
- **Errors.** 404 for an unknown job. 503 when the resume or config can't be read (logged; the
  response has no paths) or the model is unavailable. 409 when an explanation is already running.
  An unscored job still gets a guide.
- **Matcher fix found on the way.** The "Go to market" guard skipped any skill followed by "to", so
  "use Kafka to move data" didn't count Kafka in scoring, and a suggestion saying "Add Kafka to your
  skills" passed the post-check. The guard now applies to exact-case skills (Go, Swift) and to
  skills marked `ambiguous: true` in `skills.yaml` (React, Node.js, Express, Apache Spark, Excel:
  "react to feedback"), not to the rest. `forms_in` returns matches in text order. `MATCHER_VERSION`
  is part of the config version, so the next rescore recomputes every score.

## Alternatives considered
- **Read `explanation_json` and add locations and forms to it.** That would bloat every stored
  score, freeze resume locations at scoring time, and change scoring for a display concern.
- **Embedding similarity per bullet.** It would catch relevant bullets that name no dictionary
  skill. But a GET would then need Ollama and would write to the embedding cache. It's also harder
  to explain, and it still needs the keyword path as a fallback. It's a possible tie-break later;
  the job vectors are already cached.
- **Store explanations in a table.** They would survive a reload, but that needs a migration and
  invalidation for something cheap to regenerate on demand. Revisit if reloading gets annoying
  (an `explain_cache` keyed like `job_type_guess`).
- **Send the gaps to the model as "do not mention".** Less robust than checking the reply.

## Consequences
- The guide always matches the current resume and dictionary. It can disagree with a stale score;
  `score_current` makes that visible.
- Bullets that name no dictionary skill aren't ranked, and skills outside `skills.yaml` aren't
  caught by the post-check. The 8c fabrication check goes further.
- The post-check is strict: a useful sentence that names a skill you lack ("the posting stresses
  Kafka; your pipeline work is closest") is dropped too. The hiring company's name can count as a
  skill (already on the polish list), which can drop a suggestion that names the company.
- Every explanation is a fresh model call (10–30 s locally).
- Later sub-steps can reuse the pieces. 8b can select bullets by `ResumeUnit.ref`, 8c generalises
  `check_suggestions`, and the coverage before/after view can reuse `build_guide`.

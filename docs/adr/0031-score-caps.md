# 0031. Score caps: little evidence and job type

Date: 2026-12-05
Status: Accepted

## Context
The match score is a weighted average of semantic similarity, keyword coverage and requirements fit
(ADR 0011, weights 0.2/0.2/0.6). A requirement the listing doesn't state is "unknown" and neutral, and a
component that can't be computed hands its weight to the others. Both rules are right for a full listing,
but together they reward listings that say nothing:

- After the Stage 9 sources, 304 of 324 open jobs were High. Adzuna (500-character snippets) and Jooble
  (~280) averaged 86, Greenhouse (full listings, ~5,000 characters) 67.
- A snippet names 0–2 known skills, so keyword coverage is often missing (its weight goes to requirements)
  and every requirement but job type, location and seniority is unknown. Those three pass for nearly
  every ingested job, because the search filter already selected them. So the requirements component sits
  at ~1.0 and carries 75% of the weight.
- The hiring company's name counted as a skill: "Figma" in a Figma listing matched the "Figma" skill
  from the resume.

In the data, full listings name at least 4 known skills and snippets mostly 0–2, so the two kinds
separate cleanly.

## Decision
- **A cap is a ceiling applied after the weighted average** (`app/scoring/caps.py`). The average stays
  as it is, and each cap states its reason.
  - **Little evidence:** fewer than `scoring.evidence.min_skills` (3) known skills, or a description
    shorter than `min_chars` (1,000): at most `priority_thresholds.high - 1`, so Medium at most.
  - **Job type:** a failed job-type check (a type you don't search for): at most `medium - 1`, so Low.
- Only caps that actually lowered the total are stored, in `Explanation.caps` with `uncapped_total`. The
  summary and the job page say "capped at N (was M): reason". The explanation is JSON, so no migration.
- The company's whole name is removed from the description before scoring reads its skills
  (`without_company` in `score.py`), so "Figma" at Figma isn't a skill but "Swift" at Swift Navigation
  still is. (Excluding every skill the name matches was too broad.) The tailoring guide still lists
  them: telling Figma you know Figma is fine there.
- `MATCHER_VERSION` (part of the config version) is bumped, so every stored score is recomputed.

## Alternatives considered
- **Shrink toward a neutral score by evidence** (a Bayesian-style prior: `50 + (raw - 50) × confidence`).
  It keeps the order among snippets, but it's harder to explain on the job page and has a confidence
  curve to tune. With the clean split in the data, a cap is enough.
- **Treat requirements as a gate** (score = fit × requirements, so requirements can only lower it). It
  fixes the 60% "free points" more fundamentally, but it changes what the score means and invalidates the
  4c tuning. It's left for the re-tune with more labels.
- **Skip the semantic term for snippets.** That moves its weight to requirements, the inflated part.

## Consequences
- In a read-only recompute over the open jobs (stored semantic values reused): High 304 → 56,
  Medium 16 → 264. Every Adzuna/Jooble job is Medium at most; full listings keep their scores.
- Capped snippets all score 64 (with the current thresholds), so among them the list's sort (newest
  first) decides. Medium now holds the "can't tell from here, open it" jobs.
- `evaluate` reads the stored, capped totals. `tune` rebuilds totals for each weight set, so it applies
  each labelled job's lowest cap (`caps.ceiling`, rebuilt from the stored explanation) to every set;
  otherwise it would tune toward scores the dashboard no longer shows.
- Capped jobs share a total (64 or 54), and `concordance` counts ties as half, so pairs of capped jobs
  tell `tune` little.
- Not fixed here: requirements still give most jobs ~1.0, so a poor role fit with full requirements (the
  rejected Figma Data Engineer Intern, 80 → 78) stays High. That's the re-tune's job (more labels,
  possibly the gate above).

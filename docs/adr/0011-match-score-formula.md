# 0011. Match score formula

Date: 2026-10-01
Status: Accepted (Stage 4c; weights and thresholds are provisional, to be re-checked with more labels)

## Context
Spec FR-9 to FR-13a: every job gets an explainable 0-100 score and a High/Medium/Low priority, computed
locally and for free, recomputed when the resume or weights change.

## Decision
`total = 100 × Σ wᵢ·cᵢ / Σ wᵢ` over the components that exist, rounded half up.

- **semantic** (0-1): cosine similarity between the resume and the job's title + description (ADR 0012),
  rescaled so `similarity_floor` (0.40) maps to 0 and `similarity_ceiling` (0.80) to 1, because raw
  cosine for this model sits in a narrow band. `None` when Ollama is unavailable, and then it is left
  out like any other missing component.
- **keyword** (0-1): `required_share × required coverage + (1 − required_share) × nice-to-have coverage`
  (default 0.75). Skills come from a curated dictionary (`data/skills.yaml`, aliases such as JS → JavaScript)
  and section detection (requirements vs preferred vs benefits/about-us, plus "a plus"-style cues).
- **requirements** (0-1): six checks (years, degree, location/remote, work authorization, seniority, job type), each
  0-1 or *unknown*. The result is `0.5 × mean + 0.5 × worst`, so one clear miss (say "no sponsorship" when
  you need it) is not averaged away.
- **Unknown is neutral.** A check the listing doesn't ask, or the resume doesn't answer, carries no fit. A
  component that is `None` is left out and the rest are rescaled, so missing data neither helps nor hurts.
- **Priority** from config thresholds (default High ≥ 65, Medium ≥ 55), applied to the rounded total.
- **Staleness:** a stored score keeps hashes of the resume, the scoring config (weights, thresholds,
  skills dictionary, locations, embedding model and similarity band) and the job. A score stored
  without a semantic part is also stale once embeddings work again. Any change makes it stale and `score_jobs` recomputes it;
  fresh scores are skipped, so scoring after every refresh is cheap and idempotent. `today` is not hashed
  (years of experience drift daily); `rescore --force` handles long gaps.
- Candidate facts (work authorization, sponsorship, relocation) come from the resume's optional
  `application_info`, never from config or code.

## Tuning (Stage 4c)
Evaluated on 28 hand-labelled open internships (11 good, 9 ok, 8 bad: "would I apply?"), using
*concordance*: the share of (better label, worse label) pairs where the score agrees; 50% is a coin flip.

| weights semantic / keyword / requirements | agreement |
|---|---|
| 0.4 / 0.4 / 0.2 (the 4a placeholder) | 71% (80% good-vs-bad) |
| **0.2 / 0.2 / 0.6 (chosen)** | 80% |
| 0.1 / 0.1 / 0.8 (best of 66 tried) | 83% |

- Every one of the top eight weightings gave `requirements` at least 0.6. The labels follow job type and
  location, which `requirements` checks; internship descriptions are near-identical boilerplate, so
  semantic and keyword barely separate them. 0.2 / 0.2 / 0.6 sits on a plateau of near-ties and keeps both
  for role fit, instead of the single best point, which is a spike on 28 labels.
- The best-of-66 pick is optimistic (chosen on the same labels), and the labels reflect one person's taste.
  A requirement check that can't see role fit (a Data Engineer Intern the labeller rejected scores 80)
  is the known blind spot; semantic and keyword are meant to cover it.
- Thresholds 65 / 55 come from the same labels. Anything between about 57 and 63 is noise at this size.
  With weights this requirements-heavy, scores compress: the 28 internships came out 11 High, 17 Medium,
  0 Low. Spec FR-13a's default changed from 75 / 50 to match.
- The semantic similarity band (floor 0.40, ceiling 0.80) is unchanged: raw cosine spanned 0.53-0.82 on
  real jobs, and the labels cannot tune it.
- Job type became a sixth requirement check during 4c, because the first labels showed job type was the
  dominant reason a job was rejected and scoring ignored it.

## Alternatives considered
- **Cap the total (or force Low) when job type fails:** closer to how a hard filter behaves, but a rule outside
  the weighted formula. Rejected for now; revisit if mismatches still reach Medium.
- **LLM extracts skills and judges fit:** better recall, but slow, costly or non-deterministic, hard to test
  and explain. Rejected; embeddings (4b) cover part of the recall gap.
- **Plain average of requirement checks:** one fatal mismatch hides among passes.
- **Treat unknown as a fail or a pass:** punishes resumes that omit optional facts, or flatters jobs we can't judge.
- **Store only the score, recompute on read:** loses the explanation and makes lists slow (FR list < 300 ms).

## Consequences
Scores are explainable and testable, but skills missing from the dictionary only count through the semantic term, and
regex checks (years, degree, sponsorship) miss unusual phrasing; unknowns degrade to neutral instead of
wrong. Weights and thresholds are provisional: 28 labels from one person, in a small pool, support only a coarse
choice. Re-run `python -m app.scoring evaluate` and `tune` when there are more jobs and labels.

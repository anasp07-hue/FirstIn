# 0011. Match score formula

Date: 2026-10-01
Status: Draft (4a and 4b done; weights and the similarity band are finalised in 4c from labelled jobs)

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
- **Priority** from config thresholds (default High ≥ 75, Medium ≥ 50), applied to the rounded total.
- **Staleness:** a stored score keeps hashes of the resume, the scoring config (weights, thresholds,
  skills dictionary, locations, embedding model and similarity band) and the job. A score stored
  without a semantic part is also stale once embeddings work again. Any change makes it stale and `score_jobs` recomputes it;
  fresh scores are skipped, so scoring after every refresh is cheap and idempotent. `today` is not hashed
  (years of experience drift daily); `rescore --force` handles long gaps.
- Candidate facts (work authorization, sponsorship, relocation) come from the resume's optional
  `application_info`, never from config or code.

## Alternatives considered
- **LLM extracts skills and judges fit:** better recall, but slow, costly or non-deterministic, hard to test
  and explain. Rejected; embeddings (4b) cover part of the recall gap.
- **Plain average of requirement checks:** one fatal mismatch hides among passes.
- **Treat unknown as a fail or a pass:** punishes resumes that omit optional facts, or flatters jobs we can't judge.
- **Store only the score, recompute on read:** loses the explanation and makes lists slow (FR list < 300 ms).

## Consequences
Scores are explainable and testable, but skills missing from the dictionary only count through the semantic term, and
regex checks (years, degree, sponsorship) miss unusual phrasing; unknowns degrade to neutral instead of
wrong. Weights, thresholds and the similarity band are placeholders until 4c evaluates them on ~30 hand-labelled jobs.

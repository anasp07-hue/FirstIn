"""Score one job against the resume (spec FR-9 to FR-11). Pure: no database, no network."""

import re

from app.models import Job
from app.scoring.caps import apply_caps, caps_for
from app.scoring.context import ScoringContext
from app.scoring.explain import summarize
from app.scoring.extract import extract_skills
from app.scoring.keywords import keyword_coverage
from app.scoring.priority import combine, priority_for
from app.scoring.requirements import requirements_fit, run_checks
from app.scoring.types import Explanation, ScoreResult


def without_company(description: str, company: str) -> str:
    """The description minus the hiring company's own name, so "Figma" in a Figma listing isn't
    read as the Figma skill. Only the whole name goes: "Swift" still counts at Swift Navigation."""
    name = company.strip()
    if not name:
        return description
    return re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", " ", description, flags=re.IGNORECASE)


def score_job(job: Job, ctx: ScoringContext, semantic: float | None = None) -> ScoreResult:
    """`semantic` is the rescaled embedding similarity (0-1); None: embeddings unavailable."""
    config = ctx.config
    wanted = extract_skills(without_company(job.description, job.company), ctx.matcher)
    coverage = keyword_coverage(wanted, ctx.have, config.required_skill_share)
    checks = run_checks(job, ctx.candidate)
    requirements = requirements_fit(checks)

    components = {"semantic": semantic, "keyword": coverage.score, "requirements": requirements}
    uncapped, shares = combine(components, config.weights)
    # Only the caps that actually lowered the total are worth explaining.
    caps = [
        cap
        for cap in caps_for(job, len(wanted.required) + len(wanted.nice), checks, config)
        if cap.limit < uncapped
    ]
    total = apply_caps(uncapped, caps)
    explanation = Explanation(
        summary="",
        matched_required=coverage.matched_required,
        missing_required=coverage.missing_required,
        matched_nice=coverage.matched_nice,
        missing_nice=coverage.missing_nice,
        checks=checks,
        weights_used={name: round(share, 3) for name, share in shares.items()},
        caps=[cap.reason for cap in caps],
        uncapped_total=uncapped if caps else None,
    )
    explanation.summary = summarize(total, components, explanation)
    return ScoreResult(
        total=total,
        priority=priority_for(total, config.priority_thresholds),
        semantic=semantic,
        keyword=coverage.score,
        requirements=requirements,
        explanation=explanation,
    )

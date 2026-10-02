"""Score one job against the resume (spec FR-9 to FR-11). Pure: no database, no network."""

from app.models import Job
from app.scoring.context import ScoringContext
from app.scoring.explain import summarize
from app.scoring.extract import extract_skills
from app.scoring.keywords import keyword_coverage
from app.scoring.priority import combine, priority_for
from app.scoring.requirements import requirements_fit, run_checks
from app.scoring.types import Explanation, ScoreResult


def score_job(job: Job, ctx: ScoringContext, semantic: float | None = None) -> ScoreResult:
    """`semantic` is the embedding similarity (0-1) when Stage 4b supplies it; until then None."""
    config = ctx.config
    wanted = extract_skills(job.description, ctx.matcher)
    coverage = keyword_coverage(wanted, ctx.have, config.required_skill_share)
    checks = run_checks(job, ctx.candidate)
    requirements = requirements_fit(checks)

    components = {"semantic": semantic, "keyword": coverage.score, "requirements": requirements}
    total, shares = combine(components, config.weights)
    explanation = Explanation(
        summary="",
        matched_required=coverage.matched_required,
        missing_required=coverage.missing_required,
        matched_nice=coverage.matched_nice,
        missing_nice=coverage.missing_nice,
        checks=checks,
        weights_used={name: round(share, 3) for name, share in shares.items()},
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

"""/scores: recompute match scores (spec FR-12)."""

from fastapi import APIRouter

from app.api.deps import ScorerDep
from app.api.schemas import RecomputeOut

router = APIRouter(prefix="/scores", tags=["scores"])


@router.post(
    "/recompute",
    summary="Score unscored jobs and rescore out-of-date ones",
    description=(
        "Scores every job without a score and recomputes every score made from an older "
        "resume, config or listing; current scores are left alone (the same as "
        "`python -m app.scoring rescore` without `--force`). Runs to completion before "
        "answering. Problems come back in `scoring`, not as an HTTP error."
    ),
)
def recompute(scorer: ScorerDep) -> RecomputeOut:
    return RecomputeOut(scoring=scorer())

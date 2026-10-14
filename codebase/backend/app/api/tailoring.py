"""/jobs/{id}/tailoring-guide: what to change in your resume for a job (spec FR-13b, FR-13c)."""

import logging

from fastapi import APIRouter, HTTPException, status
from sqlmodel import select

from app.api.deps import (
    MODEL_BUSY,
    ConfigDep,
    EngineDep,
    LLMDep,
    SessionDep,
    model_lock,
    scoring_context_or_503,
)
from app.api.jobs import NOT_FOUND, get_job_or_404
from app.api.schemas import ExplainOut, Message, TailoringGuideOut
from app.llm import LLMError, LLMOutputError
from app.models import MatchScore
from app.scoring.service import is_current
from app.tailoring.explain import explain_guide
from app.tailoring.guide import build_guide
from app.tailoring.similarity import piece_similarity

log = logging.getLogger(__name__)
router = APIRouter(prefix="/jobs", tags=["tailoring"])
UNREADABLE = {503: {"model": Message, "description": "The resume or config can't be read."}}


@router.get(
    "/{job_id}/tailoring-guide",
    summary="Tailoring guide (rules only, no LLM)",
    description=(
        "Built on each request from the listing and your current master resume, so it reflects "
        "resume edits before a rescore. Gaps are required skills your resume doesn't show; "
        "they're listed so you can see them, never as something to add."
    ),
    responses={**NOT_FOUND, **UNREADABLE},
)
def guide(
    job_id: int, session: SessionDep, engine: EngineDep, config: ConfigDep, llm: LLMDep
) -> TailoringGuideOut:
    job = get_job_or_404(session, job_id)
    ctx = scoring_context_or_503(config, llm)
    # From the cache only: the guide never calls the model (rescoring fills the cache).
    similarity = piece_similarity(
        engine, llm, ctx.resume, job.title, job.company, job.description, cached_only=True
    )
    score = session.exec(select(MatchScore).where(MatchScore.job_id == job.id)).first()
    return TailoringGuideOut(
        guide=build_guide(job.description, ctx.resume, ctx.matcher, job.title, similarity),
        score_current=None if score is None else is_current(score, ctx, job),
    )


@router.post(
    "/{job_id}/tailoring-guide/explain",
    summary="'Explain more': suggestions written by the LLM",
    description=(
        "One call to the configured model (10-30 s locally). Nothing is saved. The listing is "
        "treated as untrusted input, and suggestions naming a skill your resume doesn't show, "
        "or containing a link, are dropped and counted in `dropped`. A POST although it changes "
        "nothing: the API refuses POSTs from other websites, so a page you visit can't make "
        "your machine run the model."
    ),
    responses={
        **NOT_FOUND,
        409: {"model": Message, "description": "The local model is busy with another request."},
        503: {"model": Message, "description": "The resume, config or model is unavailable."},
    },
)
def explain(
    job_id: int, session: SessionDep, engine: EngineDep, config: ConfigDep, llm: LLMDep
) -> ExplainOut:
    job = get_job_or_404(session, job_id)
    title, company, location, description = job.title, job.company, job.location, job.description
    session.close()  # no open connection while the model works
    if not model_lock.acquire(blocking=False):
        raise HTTPException(status.HTTP_409_CONFLICT, MODEL_BUSY)
    try:
        ctx = scoring_context_or_503(config, llm)
        suggestions, dropped = explain_guide(
            llm,
            build_guide(
                description,
                ctx.resume,
                ctx.matcher,
                title,
                # The same ranking the guide page shows (cached vectors only).
                piece_similarity(
                    engine, llm, ctx.resume, title, company, description, cached_only=True
                ),
            ),
            ctx,
            title=title,
            company=company,
            location=location,
            description=description,
        )
    except LLMOutputError as error:
        log.warning("explain for job %s: %s", job_id, error)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "the model's reply couldn't be used; try again"
        ) from None
    except LLMError as error:  # written to be actionable: "start Ollama", "ollama pull ..."
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(error)) from None
    finally:
        model_lock.release()
    return ExplainOut(suggestions=suggestions, dropped=dropped, model=llm.model)

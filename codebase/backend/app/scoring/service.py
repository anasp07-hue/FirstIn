"""Score jobs and store the results (spec FR-9, FR-12).

A stored score remembers the resume, config and job it was computed from. `score_jobs` skips
scores that still match all three and recomputes the rest, so running it after every refresh only
costs time for new or changed jobs, and editing your resume or weights re-scores everything.
Scoring replaces a job's row, so a job never has two scores.
"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import Engine
from sqlmodel import Session, select

from app.config import AppConfig
from app.llm.base import Embedder, EmbeddingError
from app.models import Job, MatchScore
from app.resume.loader import load_resume
from app.scoring.context import ScoringContext, build_context, job_version
from app.scoring.embeddings import (
    document_text,
    embed_cached,
    piece_documents,
    query_text,
    semantic_score,
)
from app.scoring.score import score_job
from app.scoring.skills import load_matcher
from app.scoring.types import Priority, ScoreResult


@dataclass
class ScoreRun:
    scored: int = 0  # computed this run
    fresh: int = 0  # already up to date, left alone
    priorities: Counter[str] = field(default_factory=Counter)  # over every job, after the run
    embedding_problem: str | None = None  # why the semantic component was skipped, if it was


def describe_run(run: ScoreRun) -> str:
    p = run.priorities
    return (
        f"Scored {run.scored} jobs ({run.fresh} already up to date). "
        f"High {p[Priority.HIGH.value]}, Medium {p[Priority.MEDIUM.value]}, "
        f"Low {p[Priority.LOW.value]}."
        + (f" Scored without embeddings: {run.embedding_problem}." if run.embedding_problem else "")
    )


def load_context(
    config: AppConfig, embedder: Embedder | None, today: date | None = None
) -> ScoringContext:
    """Read the resume and skills dictionary named in the config.

    `embedder` is handed in by the caller (normally the provider from `app.llm.build_provider`);
    None scores without the semantic component.

    Raises ResumeNotFoundError / ResumeParseError / ResumeValidationError / ConfigError.
    """
    resume = load_resume(config.resume_path)
    matcher = load_matcher(config.scoring.skills_file, config.scoring.extra_skills)
    return build_context(
        resume,
        config.scoring,
        matcher,
        config.search.locations,
        today or date.today(),
        embedder=embedder,
        job_types=list(config.search.job_types),
    )


def is_current(score: MatchScore, ctx: ScoringContext, job: Job) -> bool:
    """False when scoring would recompute `score` (FR-12). The tailoring guide asks this too."""
    # A score made while Ollama was down has no semantic part; redo it once embeddings work again.
    if score.semantic is None and ctx.embedder is not None:
        return False
    return (
        score.resume_version == ctx.resume_version
        and score.config_version == ctx.config_version
        and score.job_version == job_version(job)
    )


def _embed_jobs(
    session: Session, ctx: ScoringContext, jobs: list[Job], run: ScoreRun
) -> dict[int, float]:
    """Semantic score per job id. Empty (and `run.embedding_problem` set) if embedding fails."""
    assert ctx.embedder is not None
    config = ctx.config
    try:
        [resume_vector] = embed_cached(session, ctx.embedder, [query_text(ctx.resume_text)])
        vectors = embed_cached(
            session,
            ctx.embedder,
            [document_text(j.title, j.company, j.description) for j in jobs],
        )
    except EmbeddingError as error:
        run.embedding_problem = str(error)
        return {}
    return {
        job.id: semantic_score(
            resume_vector, vector, config.similarity_floor, config.similarity_ceiling
        )
        for job, vector in zip(jobs, vectors, strict=True)
        if job.id is not None
    }


def score_jobs(
    session: Session, ctx: ScoringContext, *, force: bool = False, now: datetime | None = None
) -> ScoreRun:
    """Score every job whose score is missing or stale (or all of them with `force`)."""
    now = now or datetime.now(UTC)
    run = ScoreRun()
    stored = {score.job_id: score for score in session.exec(select(MatchScore))}
    jobs = list(session.exec(select(Job)))
    # Embeddings are tried once per run; if they fail, every job is scored without them.
    stale: list[Job] = []
    for job in jobs:
        assert job.id is not None
        existing = stored.get(job.id)
        if existing and not force and is_current(existing, ctx, job):
            run.fresh += 1
            run.priorities[existing.priority] += 1
        else:
            stale.append(job)
    similarity = _embed_jobs(session, ctx, stale, run) if stale and ctx.embedder else {}
    if jobs and ctx.embedder and not run.embedding_problem:
        # The resume's lines too, for the tailoring ranking (ADR 0023), so the guide page can
        # read them from the cache. Unchanged lines cost nothing.
        try:
            embed_cached(session, ctx.embedder, piece_documents(ctx.resume))
        except EmbeddingError as error:
            run.embedding_problem = str(error)
    for job in stale:
        assert job.id is not None
        existing = stored.get(job.id)
        result = score_job(job, ctx, similarity.get(job.id))
        fields = _fields(result, ctx, job, now)
        if existing:
            for name, value in fields.items():
                setattr(existing, name, value)
            row = existing
        else:
            row = MatchScore(job_id=job.id, **fields)
        session.add(row)
        run.scored += 1
        run.priorities[result.priority.value] += 1
    session.commit()
    return run


def _fields(result: ScoreResult, ctx: ScoringContext, job: Job, now: datetime) -> dict[str, Any]:
    return {
        "total": result.total,
        "priority": result.priority.value,
        "semantic": result.semantic,
        "keyword": result.keyword,
        "requirements": result.requirements,
        "explanation_json": result.explanation.model_dump(mode="json"),
        "resume_version": ctx.resume_version,
        "config_version": ctx.config_version,
        "job_version": job_version(job),
        "scored_at": now,
    }


def score_all(engine: Engine, ctx: ScoringContext, *, force: bool = False) -> ScoreRun:
    with Session(engine) as session:
        return score_jobs(session, ctx, force=force)

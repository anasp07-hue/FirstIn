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
from app.models import Job, MatchScore
from app.resume.loader import load_resume
from app.scoring.context import ScoringContext, build_context, job_version
from app.scoring.score import score_job
from app.scoring.skills import load_matcher
from app.scoring.types import Priority, ScoreResult


@dataclass
class ScoreRun:
    scored: int = 0  # computed this run
    fresh: int = 0  # already up to date, left alone
    priorities: Counter[str] = field(default_factory=Counter)  # over every job, after the run


def describe_run(run: ScoreRun) -> str:
    p = run.priorities
    return (
        f"Scored {run.scored} jobs ({run.fresh} already up to date). "
        f"High {p[Priority.HIGH.value]}, Medium {p[Priority.MEDIUM.value]}, "
        f"Low {p[Priority.LOW.value]}."
    )


def load_context(config: AppConfig, today: date | None = None) -> ScoringContext:
    """Read the resume and skills dictionary named in the config.

    Raises ResumeNotFoundError / ResumeParseError / ResumeValidationError / ConfigError.
    """
    resume = load_resume(config.resume_path)
    matcher = load_matcher(config.scoring.skills_file, config.scoring.extra_skills)
    return build_context(
        resume, config.scoring, matcher, config.search.locations, today or date.today()
    )


def _is_fresh(score: MatchScore, ctx: ScoringContext, job: Job) -> bool:
    return (
        score.resume_version == ctx.resume_version
        and score.config_version == ctx.config_version
        and score.job_version == job_version(job)
    )


def score_jobs(
    session: Session, ctx: ScoringContext, *, force: bool = False, now: datetime | None = None
) -> ScoreRun:
    """Score every job whose score is missing or stale (or all of them with `force`)."""
    now = now or datetime.now(UTC)
    run = ScoreRun()
    stored = {score.job_id: score for score in session.exec(select(MatchScore))}
    for job in session.exec(select(Job)):
        assert job.id is not None
        existing = stored.get(job.id)
        if existing and not force and _is_fresh(existing, ctx, job):
            run.fresh += 1
            run.priorities[existing.priority] += 1
            continue
        result = score_job(job, ctx)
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

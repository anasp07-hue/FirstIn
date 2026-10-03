"""/stats: the numbers for the dashboard overview (spec FR-25)."""

from datetime import timedelta

from fastapi import APIRouter
from sqlalchemy import func
from sqlmodel import Session, col, select

from app.api.deps import SessionDep
from app.api.job_queries import STATUS
from app.api.schemas import DayCount, SourceHealth, StatsOut
from app.ingest.refresh import utc_now
from app.models import Application, Job, JobSourceLink, MatchScore, SourceRun

router = APIRouter(tags=["stats"])
DAYS = 30


@router.get("/stats", summary="Overview numbers")
def stats(session: SessionDep) -> StatsOut:
    total, open_jobs = session.exec(
        select(func.count(), func.count().filter(col(Job.closed_at).is_(None)))
    ).one()
    average = session.exec(select(func.avg(MatchScore.total))).one()
    by_priority = dict(
        session.exec(select(MatchScore.priority, func.count()).group_by(MatchScore.priority)).all()
    )
    by_status = dict(
        session.exec(
            select(STATUS, func.count())
            .select_from(Job)
            .outerjoin(Application, col(Application.job_id) == Job.id)
            .group_by(STATUS)
        ).all()
    )
    return StatsOut(
        total_jobs=total,
        open_jobs=open_jobs,
        average_score=round(average, 1) if average is not None else None,
        by_priority=by_priority,
        by_status=by_status,
        found_per_day=_found_per_day(session),
        sources=_source_health(session),
    )


def _found_per_day(session: Session) -> list[DayCount]:
    day = func.date(JobSourceLink.first_seen_at)
    since = utc_now() - timedelta(days=DAYS)
    rows = session.exec(
        select(day, JobSourceLink.source, func.count())
        .where(JobSourceLink.first_seen_at >= since)
        .group_by(day, JobSourceLink.source)
        .order_by(day.desc(), col(JobSourceLink.source))
    ).all()
    return [DayCount(day=d, source=source, jobs=n) for d, source, n in rows]


def _source_health(session: Session) -> list[SourceHealth]:
    """The newest run of every (source, board): healthy if it didn't fail."""
    newest = (
        select(func.max(SourceRun.id)).group_by(SourceRun.source, SourceRun.board).scalar_subquery()
    )
    runs = session.exec(
        select(SourceRun)
        .where(col(SourceRun.id).in_(newest))
        .order_by(col(SourceRun.source), col(SourceRun.board))
    )
    return [
        SourceHealth(
            source=run.source,
            board=run.board,
            healthy=run.error is None,
            last_run_at=run.finished_at,
            last_error=run.error,
        )
        for run in runs
    ]

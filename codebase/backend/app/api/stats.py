"""/stats: the numbers for the dashboard overview (spec FR-25)."""

from collections.abc import Sequence
from datetime import timedelta

from fastapi import APIRouter
from sqlalchemy import func
from sqlmodel import Session, col, select

from app.api.deps import SessionDep
from app.api.job_queries import STATUS
from app.api.schemas import BoardHealth, DayCount, SourceState, SourceSummary, StatsOut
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
    runs = _newest_runs(session)
    return StatsOut(
        total_jobs=total,
        open_jobs=open_jobs,
        average_score=round(average, 1) if average is not None else None,
        by_priority=by_priority,
        by_status=by_status,
        found_per_day=_found_per_day(session),
        sources=summarize(runs),
        problems=problems(runs),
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


def _newest_runs(session: Session) -> Sequence[SourceRun]:
    """The newest run of every (source, board). /stats sums them up per source and lists only
    the boards that didn't simply succeed: with ~2,000 company boards, a row per board is too
    many to read (ADR 0030)."""
    newest = (
        select(func.max(SourceRun.id)).group_by(SourceRun.source, SourceRun.board).scalar_subquery()
    )
    return session.exec(
        select(SourceRun)
        .where(col(SourceRun.id).in_(newest))
        .order_by(col(SourceRun.source), col(SourceRun.board))
    ).all()


def run_state(run: SourceRun) -> tuple[SourceState, str | None]:
    """A run's state and its reason. A failure wins over the rest."""
    if run.error is not None:
        return "failed", run.error
    if run.not_run_reason is not None:
        return "not_run", run.not_run_reason
    if run.incomplete_reason is not None:
        return "incomplete", run.incomplete_reason
    return "ok", None


def summarize(runs: Sequence[SourceRun]) -> list[SourceSummary]:
    """Per source: how many boards' newest runs are in each state. Sources with failures first,
    then by name."""
    summaries: dict[str, SourceSummary] = {}
    for run in runs:
        summary = summaries.get(run.source)
        if summary is None:
            summary = SourceSummary(
                source=run.source,
                boards=0,
                ok=0,
                failed=0,
                not_run=0,
                incomplete=0,
                last_run_at=run.finished_at,
            )
            summaries[run.source] = summary
        state, _ = run_state(run)
        summary.boards += 1
        setattr(summary, state, getattr(summary, state) + 1)
        summary.last_run_at = max(summary.last_run_at, run.finished_at)
    return sorted(summaries.values(), key=lambda s: (s.failed == 0, s.source))


def problems(runs: Sequence[SourceRun]) -> list[BoardHealth]:
    out: list[BoardHealth] = []
    for run in runs:
        state, reason = run_state(run)
        if state != "ok":
            out.append(
                BoardHealth(
                    source=run.source,
                    board=run.board,
                    state=state,
                    reason=reason,
                    last_run_at=run.finished_at,
                )
            )
    return out

"""/stats: the numbers for the dashboard overview (spec FR-25)."""

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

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
    boards = board_states(_newest_runs(session))
    return StatsOut(
        total_jobs=total,
        open_jobs=open_jobs,
        average_score=round(average, 1) if average is not None else None,
        by_priority=by_priority,
        by_status=by_status,
        found_per_day=_found_per_day(session),
        sources=summarize(boards),
        problems=problems(boards),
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
    """Each dashboard's newest run of every (source, board). Search sources run once per
    dashboard, so one dashboard's later success mustn't hide another's failure (board_states)."""
    newest = (
        select(func.max(SourceRun.id))
        .group_by(SourceRun.source, SourceRun.board, SourceRun.dashboard_id)
        .scalar_subquery()
    )
    return session.exec(
        select(SourceRun)
        .where(col(SourceRun.id).in_(newest))
        .order_by(col(SourceRun.source), col(SourceRun.board))
    ).all()


@dataclass(frozen=True)
class BoardState:
    source: str
    board: str
    state: SourceState
    reason: str | None
    last_run_at: datetime


# Worst first. A board's state is the worst of its dashboards' newest runs.
SEVERITY: tuple[SourceState, ...] = ("failed", "incomplete", "not_run", "ok")


def run_state(run: SourceRun) -> tuple[SourceState, str | None]:
    """A run's state and its reason. A failure wins over the rest."""
    if run.error is not None:
        return "failed", run.error
    if run.not_run_reason is not None:
        return "not_run", run.not_run_reason
    if run.incomplete_reason is not None:
        return "incomplete", run.incomplete_reason
    return "ok", None


def board_states(runs: Sequence[SourceRun]) -> list[BoardState]:
    """One state per (source, board): the worst of its dashboards' newest runs, so a board stays
    "failed" until every dashboard that saw it fail has run it again. /stats sums these up per
    source and lists only the ones that aren't ok: with ~2,000 company boards, a row per board is
    too many to read (ADR 0030)."""
    boards: dict[tuple[str, str], BoardState] = {}
    for run in runs:
        state, reason = run_state(run)
        key = (run.source, run.board)
        seen = boards.get(key)
        last = run.finished_at if seen is None else max(seen.last_run_at, run.finished_at)
        if seen is None or SEVERITY.index(state) < SEVERITY.index(seen.state):
            boards[key] = BoardState(run.source, run.board, state, reason, last)
        else:
            boards[key] = replace(seen, last_run_at=last)
    return sorted(boards.values(), key=lambda b: (b.source, b.board))


def summarize(boards: Sequence[BoardState]) -> list[SourceSummary]:
    """Per source: how many boards are in each state. Sources with failures first, then by name."""
    counts: dict[str, Counter[SourceState]] = defaultdict(Counter)
    last: dict[str, datetime] = {}
    for b in boards:
        counts[b.source][b.state] += 1
        last[b.source] = max(last.get(b.source, b.last_run_at), b.last_run_at)
    summaries = [
        SourceSummary(
            source=source,
            boards=c.total(),
            ok=c["ok"],
            failed=c["failed"],
            not_run=c["not_run"],
            incomplete=c["incomplete"],
            last_run_at=last[source],
        )
        for source, c in counts.items()
    ]
    return sorted(summaries, key=lambda s: (s.failed == 0, s.source))


def problems(boards: Sequence[BoardState]) -> list[BoardHealth]:
    return [
        BoardHealth(
            source=b.source,
            board=b.board,
            state=b.state,
            reason=b.reason,
            last_run_at=b.last_run_at,
        )
        for b in boards
        if b.state != "ok"
    ]

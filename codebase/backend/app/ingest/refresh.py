"""Refresh one dashboard: search every source for its keywords and save what matches (FR-5a).

    for each board:
        fetch + normalize + filter      (app/ingest/run.py; no database open)
        one transaction:                save_board + a SourceRun row, committed together

The network call happens outside the transaction. SQLite allows one writer at a time, so a
transaction held open during a slow fetch would block everything else that wants to write.
Each board commits on its own: a crash halfway keeps the boards already done, and running the
refresh again is safe because saving is idempotent.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import Engine
from sqlmodel import Session

from app.config import SearchDefaults
from app.ingest.filters import add_terms, expand_keywords
from app.ingest.run import BoardResult, Classify, process_board
from app.ingest.store import BoardCounts, save_board
from app.models import Dashboard, SourceRun
from app.sources.base import JobSource, SearchQuery

log = logging.getLogger(__name__)
# A dashboard's keywords -> related titles to search too (app/dashboards/similar.py).
SimilarTitles = Callable[[list[str]], list[str]]
MAX_ERROR_CHARS = 500  # what's kept in SourceRun.error


def _first_line(error: Exception) -> str:
    lines = str(error).splitlines()
    return lines[0][:300] if lines else ""


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class BoardOutcome:
    result: BoardResult
    counts: BoardCounts


@dataclass
class RefreshReport:
    keywords: list[str]  # after expansion with keyword groups
    boards: list[BoardOutcome] = field(default_factory=list)

    @property
    def boards_ok(self) -> int:
        return sum(1 for board in self.boards if board.result.error is None)


def refresh_dashboard(
    engine: Engine,
    dashboard_id: int,
    sources: list[JobSource],
    groups: list[list[str]],
    search: SearchDefaults,
    clock: Callable[[], datetime] = utc_now,
    on_board: Callable[[BoardOutcome], None] | None = None,
    classify: Classify | None = None,
    similar: SimilarTitles | None = None,
) -> RefreshReport:
    """Optional LLM helpers (Stage 7): `classify` decides job types the rules can't
    (app/ingest/job_type_llm.py); `similar` adds related titles when "Include similar
    listings" is on (app/dashboards/similar.py)."""
    with Session(engine) as session:
        dashboard = session.get(Dashboard, dashboard_id)
        if dashboard is None:
            raise ValueError(f"no dashboard with id {dashboard_id}")
        typed, include_similar = list(dashboard.keywords), dashboard.include_similar
    keywords = expand_keywords(typed, groups if include_similar else [])
    if include_similar and similar is not None:
        try:  # outside the session: it may call the LLM
            keywords = add_terms(keywords, similar(typed))
        except Exception:  # suggestions are extra; never let them stop the refresh (FR-8)
            log.exception("couldn't get similar titles; searching without them")

    report = RefreshReport(keywords=keywords)
    query = SearchQuery(keywords=keywords, exclude_keywords=search.exclude_keywords)
    for source in sources:
        started_at = clock()
        result = process_board(source, query, search, started_at, classify)
        try:
            with Session(engine) as session:
                counts = save_board(session, dashboard_id, result, clock())
                session.add(_source_run(dashboard_id, result, counts, started_at, clock()))
                session.commit()
        except Exception as error:  # one board's save must not stop the others (FR-8)
            # Leaving the `with` block without commit rolled this board's changes back. The
            # full error goes to the log; the run log keeps a short first line, because database
            # errors include the SQL and the job text that was being written.
            log.exception("couldn't save %s", result.label)
            result.error = f"couldn't save: {type(error).__name__}: {_first_line(error)}"
            counts = BoardCounts(close_skipped_reason="save failed")
            with Session(engine) as session:
                session.add(_source_run(dashboard_id, result, counts, started_at, clock()))
                session.commit()
        outcome = BoardOutcome(result, counts)
        report.boards.append(outcome)
        if on_board:
            on_board(outcome)

    # Only a refresh that reached at least one board counts; Stage 10 uses this to decide which
    # dashboards are stale.
    if report.boards_ok:
        with Session(engine) as session:
            dashboard = session.get(Dashboard, dashboard_id)
            if dashboard is not None:
                dashboard.last_refreshed_at = clock()
                session.commit()
    return report


def _source_run(
    dashboard_id: int,
    result: BoardResult,
    counts: BoardCounts,
    started_at: datetime,
    finished_at: datetime,
) -> SourceRun:
    return SourceRun(
        dashboard_id=dashboard_id,
        source=result.source,
        board=result.board,
        started_at=started_at,
        finished_at=finished_at,
        fetched=result.fetched,
        matched=result.kept,
        skipped=result.skipped + counts.duplicate_ids,
        new=counts.new,
        updated=counts.updated,
        closed=counts.closed,
        reopened=counts.reopened,
        error=result.error[:MAX_ERROR_CHARS] if result.error else None,
        close_skipped_reason=counts.close_skipped_reason,
    )

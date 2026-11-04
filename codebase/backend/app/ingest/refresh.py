"""Refresh one dashboard: search every source for its keywords and save what matches (FR-5a).

    for each board:
        search sources only:            since-date and call budget read from the database
        fetch + normalize + filter      (app/ingest/run.py; no database open)
        budgeted sources only:          the calls made, committed on their own
        one transaction:                save_board + a SourceRun row (+ a search source's new
                                        since-date, if its search was complete), committed together

The network call happens outside the transaction. SQLite allows one writer at a time, so a
transaction held open during a slow fetch would block everything else that wants to write.
Each board commits on its own: a crash halfway keeps the boards already done, and running the
refresh again is safe because saving is idempotent.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import Engine
from sqlmodel import Session

from app.config import SearchDefaults
from app.ingest.call_counts import add_calls, calls_ever, calls_on
from app.ingest.filters import add_terms, expand_keywords
from app.ingest.run import BoardResult, Classify, process_board
from app.ingest.search_window import (
    advance_watermark,
    load_watermark,
    search_fingerprint,
    since_for,
)
from app.ingest.store import BoardCounts, save_board
from app.models import Dashboard, SourceRun
from app.sources.base import JobSource, SearchQuery
from app.sources.http import scrub
from app.sources.search import SearchSource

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
        return sum(1 for board in self.boards if board.result.ok)

    @property
    def boards_not_run(self) -> int:
        return sum(1 for board in self.boards if board.result.not_run_reason is not None)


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
    secrets: Sequence[str] = (),
    search_overlap_days: int = 2,
) -> RefreshReport:
    """Optional LLM helpers (Stage 7): `classify` decides job types the rules can't
    (app/ingest/job_type_llm.py); `similar` adds related titles when "Include similar
    listings" is on (app/dashboards/similar.py).

    Search sources get a since-date per dashboard (app/ingest/search_window.py), searched back
    `search_overlap_days` further than the last complete search.

    `secrets` are the API keys in use; they're scrubbed from the run log's text once more before
    it's saved (PoliteHttp already does, but an adapter bug's message might not go through it).
    """
    with Session(engine) as session:
        dashboard = session.get(Dashboard, dashboard_id)
        if dashboard is None:
            raise ValueError(f"no dashboard with id {dashboard_id}")
        typed, include_similar = list(dashboard.keywords), dashboard.include_similar
    # Typed keywords first, then their synonyms, then similar titles: search APIs make one call
    # per keyword and may stop at a cap, so the order says which matter most.
    keywords = add_terms(typed, expand_keywords(typed, groups if include_similar else []))
    if include_similar and similar is not None:
        try:  # outside the session: it may call the LLM
            keywords = add_terms(keywords, similar(typed))
        except Exception:  # suggestions are extra; never let them stop the refresh (FR-8)
            log.exception("couldn't get similar titles; searching without them")

    report = RefreshReport(keywords=keywords)
    query = SearchQuery(
        keywords=keywords, exclude_keywords=search.exclude_keywords, job_types=search.job_types
    )
    for source in sources:
        started_at = clock()
        source_query, query_hash, budget = query, None, None
        if isinstance(source, SearchSource):
            query_hash = search_fingerprint(
                query, search, source.search_settings, source.max_keywords
            )
            budget = source.budget
            try:
                source_query = _with_since(
                    engine, dashboard_id, source, query, query_hash, started_at, search,
                    search_overlap_days,
                )  # fmt: skip
            except Exception as error:  # one source's bookkeeping must not stop the others
                log.exception("couldn't read the since-date or call count of %s", source.label)
                result = BoardResult(
                    label=source.label, source=source.name, board=source.board,
                    error=f"couldn't read its since-date or call count: {type(error).__name__}",
                )  # fmt: skip
                _save_failed_run(engine, dashboard_id, result, started_at, clock(), secrets)
                outcome = BoardOutcome(result, BoardCounts(close_skipped_reason="not fetched"))
                report.boards.append(outcome)
                if on_board:
                    on_board(outcome)
                continue
        result = process_board(source, source_query, search, started_at, classify)
        result.since = source_query.since
        if budget is not None:
            result.calls = budget.made
            _record_calls(engine, source.name, started_at, budget.made)
        try:
            with Session(engine) as session:
                counts = save_board(
                    session, dashboard_id, result, clock(), max_age_days=search.max_age_days
                )
                if query_hash is not None and result.ok and result.incomplete_reason is None:
                    # started_at, not now: jobs posted while the fetch ran aren't missed.
                    advance_watermark(
                        session, dashboard_id, source.name, source.board, query_hash, started_at
                    )
                session.add(_source_run(dashboard_id, result, counts, started_at, clock(), secrets))
                session.commit()
        except Exception as error:  # one board's save must not stop the others (FR-8)
            # Leaving the `with` block without commit rolled this board's changes back. The
            # full error goes to the log; the run log keeps a short first line, because database
            # errors include the SQL and the job text that was being written.
            log.exception("couldn't save %s", result.label)
            result.error = f"couldn't save: {type(error).__name__}: {_first_line(error)}"
            counts = BoardCounts(close_skipped_reason="save failed")
            with Session(engine) as session:
                session.add(_source_run(dashboard_id, result, counts, started_at, clock(), secrets))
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


def _with_since(
    engine: Engine,
    dashboard_id: int,
    source: SearchSource,
    query: SearchQuery,
    query_hash: str,
    started_at: datetime,
    search: SearchDefaults,
    overlap_days: int,
) -> SearchQuery:
    """The query with this source's since-date, and its budget loaded with today's calls."""
    with Session(engine) as session:
        mark = load_watermark(session, dashboard_id, source.name, source.board)
        since = since_for(
            mark.last_searched_at if mark else None,
            mark.query_hash if mark else None,
            query_hash,
            started_at,
            overlap_days,
            search.max_age_days,
        )
        if source.budget is not None:
            day = started_at.date()
            source.budget.start(
                calls_on(session, source.name, day), calls_ever(session, source.name)
            )
    return query.model_copy(update={"since": since})


def _save_failed_run(
    engine: Engine,
    dashboard_id: int,
    result: BoardResult,
    started_at: datetime,
    finished_at: datetime,
    secrets: Sequence[str],
) -> None:
    counts = BoardCounts(close_skipped_reason="save failed")
    with Session(engine) as session:
        session.add(_source_run(dashboard_id, result, counts, started_at, finished_at, secrets))
        session.commit()


def _record_calls(engine: Engine, source: str, started_at: datetime, calls: int) -> None:
    """Add a fetch's calls to the day's count, in a commit of its own (app/ingest/call_counts.py).
    A failure here is logged, not raised: the jobs are still worth saving."""
    try:
        with Session(engine) as session:
            add_calls(session, source, started_at.date(), calls)
            session.commit()
    except Exception:
        log.exception("couldn't record %d calls to %s", calls, source)


def _text(value: str | None, secrets: Sequence[str]) -> str | None:
    return scrub(value, secrets)[:MAX_ERROR_CHARS] if value else None


def _source_run(
    dashboard_id: int,
    result: BoardResult,
    counts: BoardCounts,
    started_at: datetime,
    finished_at: datetime,
    secrets: Sequence[str] = (),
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
        error=_text(result.error, secrets),
        not_run_reason=_text(result.not_run_reason, secrets),
        incomplete_reason=_text(result.incomplete_reason, secrets),
        close_skipped_reason=counts.close_skipped_reason,
    )

"""Refresh dashboards: search every source for their keywords and save what matches (FR-5a, FR-8b).

Several dashboards are refreshed in one pass, so each company board is fetched once (FR-8b):

    company boards, in parallel by host, saved one at a time as they arrive:
        fetch + normalize                (app/ingest/fetch_pass.py; no database open), with every
                                         dashboard's keywords together (only SmartRecruiters uses
                                         them, to pick which jobs to fetch in full)
        per dashboard: filter, then one transaction: save_board + a SourceRun row
    then per dashboard, each search source:
        since-date and call budget read from the database
        fetch + normalize + filter
        the calls made, committed on their own
        one transaction: save_board + a SourceRun row (+ the new since-date, if the search was
        complete), committed together

The network call happens outside the transaction. SQLite allows one writer at a time, so a
transaction held open during a slow fetch would block everything else that wants to write.
Each board commits on its own: a crash halfway keeps the boards already done, and running the
refresh again is safe because saving is idempotent. That's also why one fetch can be saved once
per dashboard: the first save updates and closes the board's jobs, and the later ones find
nothing left to change except their own dashboard's matches.
"""

import logging
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import Engine
from sqlmodel import Session

from app.config import SearchDefaults
from app.ingest.board_cache import BoardCache
from app.ingest.call_counts import add_calls, calls_ever, calls_on
from app.ingest.fetch_pass import fetch_boards
from app.ingest.filters import add_terms, expand_keywords
from app.ingest.run import (
    BoardResult,
    Classify,
    filter_board,
    process_board,
)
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
    boards: list[BoardOutcome] = field(default_factory=list)  # in the order of `sources`

    @property
    def boards_ok(self) -> int:
        return sum(1 for board in self.boards if board.result.ok)

    @property
    def boards_not_run(self) -> int:
        return sum(1 for board in self.boards if board.result.not_run_reason is not None)


@dataclass
class _Plan:
    """One dashboard in a refresh: its id, its expanded keywords and its outcomes so far."""

    dashboard_id: int
    query: SearchQuery
    outcomes: list[tuple[int, BoardOutcome]] = field(default_factory=list)  # (source index, ...)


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
    cache: BoardCache | None = None,
) -> RefreshReport:
    """Refresh one dashboard: `refresh_dashboards` with one id."""
    reports = refresh_dashboards(
        engine,
        [dashboard_id],
        sources,
        groups,
        search,
        clock=clock,
        on_board=(lambda _id, outcome: on_board(outcome)) if on_board else None,
        classify=classify,
        similar=similar,
        secrets=secrets,
        search_overlap_days=search_overlap_days,
        cache=cache,
    )
    return reports[dashboard_id]


def refresh_dashboards(
    engine: Engine,
    dashboard_ids: Sequence[int],
    sources: list[JobSource],
    groups: list[list[str]],
    search: SearchDefaults,
    *,
    clock: Callable[[], datetime] = utc_now,
    on_board: Callable[[int, BoardOutcome], None] | None = None,
    classify: Classify | None = None,
    similar: SimilarTitles | None = None,
    secrets: Sequence[str] = (),
    search_overlap_days: int = 2,
    cache: BoardCache | None = None,
) -> dict[int, RefreshReport]:
    """Refresh every dashboard in `dashboard_ids`, fetching each company board once for all of
    them. Returns each dashboard's report; `on_board(dashboard_id, outcome)` is called after
    each board is saved for a dashboard. Raises ValueError, before fetching anything, if an id
    isn't a dashboard.

    Optional LLM helpers (Stage 7): `classify` decides job types the rules can't
    (app/ingest/job_type_llm.py); `similar` adds related titles when "Include similar
    listings" is on (app/dashboards/similar.py).

    Search sources get a since-date per dashboard (app/ingest/search_window.py), searched back
    `search_overlap_days` further than the last complete search.

    With `cache`, a company board fetched recently is read from it instead (FR-8b, FR-29).

    `secrets` are the API keys in use; they're scrubbed from the run log's text once more before
    it's saved (PoliteHttp already does, but an adapter bug's message might not go through it).
    """
    plans = [_plan(engine, dashboard_id, groups, search, similar) for dashboard_id in dashboard_ids]

    def saved(plan: _Plan, index: int, outcome: BoardOutcome) -> None:
        plan.outcomes.append((index, outcome))
        if on_board:
            on_board(plan.dashboard_id, outcome)

    boards = [
        (i, source) for i, source in enumerate(sources) if not isinstance(source, SearchSource)
    ]
    searches = [(i, source) for i, source in enumerate(sources) if isinstance(source, SearchSource)]

    # Company boards: one fetch, filtered and saved per dashboard.
    # Fetched in parallel by host (app/ingest/fetch_pass.py), saved here as each one arrives.
    together = _together([plan.query for plan in plans], search)
    with closing(fetch_boards(boards, together, cache, clock)) as fetched_boards:
        for fetched in fetched_boards:
            started_at = fetched.started_at
            for plan in plans:
                result = filter_board(
                    fetched.board, plan.query.keywords, search, started_at, classify
                )
                counts = _save(
                    engine, plan.dashboard_id, result, started_at, clock, secrets, search
                )
                saved(plan, fetched.index, BoardOutcome(result, counts))

    # Search APIs: their query, since-date and budget are each dashboard's own.
    for plan in plans:
        for index, source in searches:
            outcome = _refresh_search(
                engine, plan, source, search, classify, clock, secrets, search_overlap_days
            )
            saved(plan, index, outcome)

    reports: dict[int, RefreshReport] = {}
    for plan in plans:
        report = RefreshReport(keywords=plan.query.keywords)
        report.boards = [outcome for _, outcome in sorted(plan.outcomes, key=lambda o: o[0])]
        reports[plan.dashboard_id] = report
        # Only a refresh that reached at least one board counts; Stage 10 uses this to decide
        # which dashboards are stale.
        if report.boards_ok:
            with Session(engine) as session:
                dashboard = session.get(Dashboard, plan.dashboard_id)
                if dashboard is not None:
                    dashboard.last_refreshed_at = clock()
                    session.commit()
    return reports


def _plan(
    engine: Engine,
    dashboard_id: int,
    groups: list[list[str]],
    search: SearchDefaults,
    similar: SimilarTitles | None,
) -> _Plan:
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
    query = SearchQuery(
        keywords=keywords, exclude_keywords=search.exclude_keywords, job_types=search.job_types
    )
    return _Plan(dashboard_id, query)


def _together(queries: list[SearchQuery], search: SearchDefaults) -> SearchQuery:
    """One query with every dashboard's keywords, for fetching a company board once for all of
    them. Exclude words and job types are the same for every dashboard (they're config)."""
    keywords: list[str] = []
    for query in queries:
        keywords = add_terms(keywords, query.keywords)
    return SearchQuery(
        keywords=keywords,
        keyword_sets=[query.keywords for query in queries],
        exclude_keywords=search.exclude_keywords,
        job_types=search.job_types,
    )


def _refresh_search(
    engine: Engine,
    plan: _Plan,
    source: SearchSource,
    search: SearchDefaults,
    classify: Classify | None,
    clock: Callable[[], datetime],
    secrets: Sequence[str],
    overlap_days: int,
) -> BoardOutcome:
    """One search source for one dashboard: since-date and budget in, calls and since-date out."""
    started_at = clock()
    query_hash = search_fingerprint(plan.query, search, source.search_settings, source.max_keywords)
    try:
        query = _with_since(
            engine, plan.dashboard_id, source, plan.query, query_hash, started_at, search,
            overlap_days,
        )  # fmt: skip
    except Exception as error:  # one source's bookkeeping must not stop the others
        log.exception("couldn't read the since-date or call count of %s", source.label)
        result = BoardResult(
            label=source.label, source=source.name, board=source.board,
            error=f"couldn't read its since-date or call count: {type(error).__name__}",
        )  # fmt: skip
        _save_failed_run(engine, plan.dashboard_id, result, started_at, clock(), secrets)
        return BoardOutcome(result, BoardCounts(close_skipped_reason="not fetched"))
    result = process_board(source, query, search, started_at, classify)
    result.since = query.since
    if source.budget is not None:
        result.calls = source.budget.made
        _record_calls(engine, source.name, started_at, source.budget.made)
    watermark = (source, query_hash) if result.ok and result.incomplete_reason is None else None
    counts = _save(engine, plan.dashboard_id, result, started_at, clock, secrets, search, watermark)
    return BoardOutcome(result, counts)


def _save(
    engine: Engine,
    dashboard_id: int,
    result: BoardResult,
    started_at: datetime,
    clock: Callable[[], datetime],
    secrets: Sequence[str],
    search: SearchDefaults,
    watermark: tuple[SearchSource, str] | None = None,
) -> BoardCounts:
    """One transaction: the board's jobs, its SourceRun row and (for a complete search) the
    search source's new since-date. A failure rolls the board back and saves only the run log.

    The result's error and reasons are scrubbed of API keys first, so the refresh's response
    (the dashboard's toast) shows the same text as the run log."""
    result.error = _text(result.error, secrets)
    result.not_run_reason = _text(result.not_run_reason, secrets)
    result.incomplete_reason = _text(result.incomplete_reason, secrets)
    try:
        with Session(engine) as session:
            counts = save_board(
                session, dashboard_id, result, clock(), max_age_days=search.max_age_days
            )
            if watermark is not None:
                source, query_hash = watermark
                # started_at, not now: jobs posted while the fetch ran aren't missed.
                advance_watermark(
                    session, dashboard_id, source.name, source.board, query_hash, started_at
                )
            session.add(_source_run(dashboard_id, result, counts, started_at, clock(), secrets))
            session.commit()
        return counts
    except Exception as error:  # one board's save must not stop the others (FR-8)
        # Leaving the `with` block without commit rolled this board's changes back. The full
        # error goes to the log; the run log keeps a short first line, because database errors
        # include the SQL and the job text that was being written.
        log.exception("couldn't save %s", result.label)
        result.error = f"couldn't save: {type(error).__name__}: {_first_line(error)}"
        counts = BoardCounts(close_skipped_reason="save failed")
        with Session(engine) as session:
            session.add(_source_run(dashboard_id, result, counts, started_at, clock(), secrets))
            session.commit()
        return counts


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

"""/dashboards: saved keyword searches (spec FR-5a, FR-20a)."""

import logging
import threading

from fastapi import APIRouter, HTTPException, status
from sqlmodel import Session

from app.api.deps import RefresherDep, ScorerDep, SessionDep
from app.api.schemas import (
    DashboardCreate,
    DashboardFilters,
    DashboardOut,
    DashboardUpdate,
    Message,
    RefreshBoardOut,
    RefreshOut,
)
from app.config import ConfigError
from app.dashboards.service import (
    DashboardError,
    DuplicateDashboardError,
    create_dashboard,
    job_counts,
    list_dashboards,
    new_counts,
    update_dashboard,
)
from app.dashboards.similar import normalize, stored_titles
from app.ingest.refresh import RefreshReport, utc_now
from app.models import Dashboard

log = logging.getLogger(__name__)
# Dashboards being refreshed right now. Only one refresh runs at a time: a second would repeat the
# requests to every board and fight over the database, so it is refused instead.
_refreshing: set[int] = set()
_refreshing_lock = threading.Lock()

router = APIRouter(prefix="/dashboards", tags=["dashboards"])
NOT_FOUND = {404: {"model": Message, "description": "No dashboard with that id."}}


def _out(
    dashboard: Dashboard,
    counts: dict[int, tuple[int, int]],
    new: dict[int, int],
    similar: dict[str, list[str]],
) -> DashboardOut:
    """`similar` is stored_titles() for (at least) this dashboard's keywords."""
    assert dashboard.id is not None
    open_jobs, total = counts.get(dashboard.id, (0, 0))
    return DashboardOut(
        id=dashboard.id,
        name=dashboard.name,
        keywords=dashboard.keywords,
        include_similar=dashboard.include_similar,
        created_at=dashboard.created_at,
        last_refreshed_at=dashboard.last_refreshed_at,
        last_viewed_at=dashboard.last_viewed_at,
        filters=DashboardFilters.model_validate(dashboard.filters_json),
        open_jobs=open_jobs,
        total_jobs=total,
        new_jobs=new.get(dashboard.id, 0),
        similar_titles={
            keyword: similar[normalize(keyword)]
            for keyword in dashboard.keywords
            if normalize(keyword) in similar
        },
    )


def _one(session: Session, dashboard: Dashboard) -> DashboardOut:
    similar = stored_titles(session, dashboard.keywords)
    return _out(dashboard, job_counts(session), new_counts(session), similar)


def _get(session: Session, dashboard_id: int) -> Dashboard:
    dashboard = session.get(Dashboard, dashboard_id)
    if dashboard is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no dashboard with id {dashboard_id}")
    return dashboard


def _raise(error: DashboardError) -> HTTPException:
    code = (
        status.HTTP_409_CONFLICT
        if isinstance(error, DuplicateDashboardError)
        else status.HTTP_422_UNPROCESSABLE_CONTENT
    )
    return HTTPException(code, str(error))


@router.get("", summary="List dashboards")
def list_all(session: SessionDep) -> list[DashboardOut]:
    dashboards = list_dashboards(session)
    counts, new = job_counts(session), new_counts(session)
    similar = stored_titles(session, [k for d in dashboards for k in d.keywords])
    return [_out(d, counts, new, similar) for d in dashboards]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Create a dashboard",
    responses={409: {"model": Message, "description": "The name is taken."}},
)
def create(body: DashboardCreate, session: SessionDep) -> DashboardOut:
    try:
        dashboard = create_dashboard(
            session,
            body.name,
            body.keywords,
            body.include_similar,
            utc_now(),
            body.filters.model_dump(mode="json"),
        )
    except DashboardError as error:
        raise _raise(error) from None
    return _out(dashboard, {}, {}, stored_titles(session, dashboard.keywords))


@router.patch(
    "/{dashboard_id}",
    summary="Rename or edit a dashboard",
    responses={**NOT_FOUND, 409: {"model": Message, "description": "The name is taken."}},
)
def update(dashboard_id: int, body: DashboardUpdate, session: SessionDep) -> DashboardOut:
    dashboard = _get(session, dashboard_id)
    try:
        update_dashboard(
            session,
            dashboard,
            name=body.name,
            keywords_input=body.keywords,
            include_similar=body.include_similar,
            filters=body.filters.model_dump(mode="json") if body.filters is not None else None,
        )
    except DashboardError as error:
        raise _raise(error) from None
    return _one(session, dashboard)


@router.post(
    "/{dashboard_id}/viewed",
    summary="Mark a dashboard as viewed now",
    description="Resets its `new_jobs` count. The frontend calls this when the dashboard opens.",
    responses=NOT_FOUND,
)
def mark_viewed(dashboard_id: int, session: SessionDep) -> DashboardOut:
    dashboard = _get(session, dashboard_id)
    dashboard.last_viewed_at = utc_now()
    session.add(dashboard)
    session.commit()
    session.refresh(dashboard)
    return _one(session, dashboard)


@router.delete(
    "/{dashboard_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a dashboard (its jobs stay in the database)",
    responses=NOT_FOUND,
)
def delete(dashboard_id: int, session: SessionDep) -> None:
    session.delete(_get(session, dashboard_id))
    session.commit()


@router.post(
    "/{dashboard_id}/refresh",
    summary="Search every source for this dashboard's keywords",
    description=(
        "Fetches every configured company board, saves what matches, then scores new jobs. "
        "It runs to completion before answering, which takes tens of seconds. One failing "
        "board is reported in `boards`, not as an HTTP error."
    ),
    responses={
        **NOT_FOUND,
        409: {"model": Message, "description": "A refresh is already running."},
        503: {"model": Message, "description": "The config can't be read."},
    },
)
def refresh(
    dashboard_id: int, session: SessionDep, refresher: RefresherDep, scorer: ScorerDep
) -> RefreshOut:
    _get(session, dashboard_id)
    session.close()  # release the connection; the refresh opens its own sessions
    with _refreshing_lock:
        if (
            _refreshing
        ):  # any dashboard: they all fetch the same boards, so overlap doubles the load
            raise HTTPException(status.HTTP_409_CONFLICT, "a refresh is already running")
        _refreshing.add(dashboard_id)
    try:
        report = refresher(dashboard_id)
    except ConfigError:
        # The message names file paths, so it goes to the log, not the response.
        log.exception("refresh failed: config can't be read")
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "the config couldn't be read; see the server log",
        ) from None
    finally:
        with _refreshing_lock:
            _refreshing.discard(dashboard_id)
    return _refresh_out(report, scorer())


def _refresh_out(report: RefreshReport, scoring: str | None) -> RefreshOut:
    boards = [
        RefreshBoardOut(
            source=o.result.source,
            board=o.result.board,
            fetched=o.result.fetched,
            matched=o.result.kept,
            skipped=o.result.skipped,
            new=o.counts.new,
            updated=o.counts.updated,
            closed=o.counts.closed,
            reopened=o.counts.reopened,
            error=o.result.error,
            not_run_reason=o.result.not_run_reason,
            incomplete_reason=o.result.incomplete_reason,
        )
        for o in report.boards
    ]
    return RefreshOut(
        keywords=report.keywords,
        boards=boards,
        boards_ok=report.boards_ok,
        boards_failed=len(boards) - report.boards_ok - report.boards_not_run,
        boards_not_run=report.boards_not_run,
        scoring=scoring,
    )

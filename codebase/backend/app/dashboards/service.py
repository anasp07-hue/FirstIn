"""Create, find, list and delete dashboards. Each function takes a Session, so the CLI now and the
API in Stage 5 share the same code."""

from datetime import datetime
from typing import Any

from sqlalchemy import func, or_
from sqlmodel import Session, col, select

from app.dashboards.keywords import clean_keywords, parse_keywords
from app.models import Dashboard, DashboardJob, Job


class DashboardError(Exception):
    """A dashboard request that can't be done; the message says why."""


class DuplicateDashboardError(DashboardError):
    """Another dashboard already has this name (the API answers 409)."""


def _keywords(value: str | list[str]) -> list[str]:
    """A comma-separated string (the CLI's box) or an already separate list (the API)."""
    return parse_keywords(value) if isinstance(value, str) else clean_keywords(value)


def create_dashboard(
    session: Session,
    name: str,
    keywords_input: str | list[str],
    include_similar: bool,
    now: datetime,
    filters: dict[str, Any] | None = None,
) -> Dashboard:
    name = " ".join(name.split())
    if not name:
        raise DashboardError("a dashboard needs a name")
    try:
        keywords = _keywords(keywords_input)
    except ValueError as error:
        raise DashboardError(str(error)) from None
    if find_dashboard(session, name) is not None:
        raise DuplicateDashboardError(f'a dashboard named "{name}" already exists')
    dashboard = Dashboard(
        name=name,
        keywords=keywords,
        include_similar=include_similar,
        created_at=now,
        filters_json=filters or {},
    )
    session.add(dashboard)
    session.commit()
    session.refresh(dashboard)
    return dashboard


def find_dashboard(session: Session, name: str) -> Dashboard | None:
    return session.exec(select(Dashboard).where(Dashboard.name == " ".join(name.split()))).first()


def get_dashboard(session: Session, name: str) -> Dashboard:
    dashboard = find_dashboard(session, name)
    if dashboard is None:
        names = [d.name for d in list_dashboards(session)]
        existing = ", ".join(f'"{n}"' for n in names) if names else "none yet"
        raise DashboardError(f'no dashboard named "{name}" (existing: {existing})')
    return dashboard


def list_dashboards(session: Session) -> list[Dashboard]:
    return list(session.exec(select(Dashboard).order_by(col(Dashboard.name))).all())


def job_counts(session: Session) -> dict[int, tuple[int, int]]:
    """dashboard id -> (open jobs, all jobs)."""
    rows = session.exec(
        select(
            DashboardJob.dashboard_id,
            func.count(col(Job.id)).filter(col(Job.closed_at).is_(None)),
            func.count(col(Job.id)),
        )
        .join(Job, col(Job.id) == DashboardJob.job_id)
        .group_by(DashboardJob.dashboard_id)
    ).all()
    return {dashboard_id: (open_, total) for dashboard_id, open_, total in rows}


def new_counts(session: Session) -> dict[int, int]:
    """dashboard id -> open jobs added since the dashboard was last viewed (all, if never)."""
    rows = session.exec(
        select(DashboardJob.dashboard_id, func.count())
        .join(Dashboard, col(Dashboard.id) == DashboardJob.dashboard_id)
        .join(Job, col(Job.id) == DashboardJob.job_id)
        .where(
            col(Job.closed_at).is_(None),
            or_(
                col(Dashboard.last_viewed_at).is_(None),
                col(DashboardJob.added_at) > col(Dashboard.last_viewed_at),
            ),
        )
        .group_by(DashboardJob.dashboard_id)
    ).all()
    return dict(rows)


def delete_dashboard(session: Session, name: str) -> None:
    """Deletes the dashboard and its links to jobs (cascade), never the jobs themselves."""
    session.delete(get_dashboard(session, name))
    session.commit()


def update_dashboard(
    session: Session,
    dashboard: Dashboard,
    name: str | None = None,
    keywords_input: str | list[str] | None = None,
    include_similar: bool | None = None,
    filters: dict[str, Any] | None = None,
) -> Dashboard:
    """Change the fields that are given. Keywords are parsed the same way as on create."""
    if name is not None:
        name = " ".join(name.split())
        if not name:
            raise DashboardError("a dashboard needs a name")
        other = find_dashboard(session, name)
        if other is not None and other.id != dashboard.id:
            raise DuplicateDashboardError(f'a dashboard named "{name}" already exists')
        dashboard.name = name
    if keywords_input is not None:
        try:
            dashboard.keywords = _keywords(keywords_input)  # a new list, so the change is seen
        except ValueError as error:
            raise DashboardError(str(error)) from None
    if include_similar is not None:
        dashboard.include_similar = include_similar
    if filters is not None:
        dashboard.filters_json = filters
    session.add(dashboard)
    session.commit()
    session.refresh(dashboard)
    return dashboard

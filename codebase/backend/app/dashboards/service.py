"""Create, find, list and delete dashboards. Each function takes a Session, so the CLI now and the
API in Stage 5 share the same code."""

from datetime import datetime

from sqlalchemy import func
from sqlmodel import Session, col, select

from app.dashboards.keywords import parse_keywords
from app.models import Dashboard, DashboardJob, Job


class DashboardError(Exception):
    """A dashboard request that can't be done; the message says why."""


def create_dashboard(
    session: Session, name: str, keywords_text: str, include_similar: bool, now: datetime
) -> Dashboard:
    name = " ".join(name.split())
    if not name:
        raise DashboardError("a dashboard needs a name")
    try:
        keywords = parse_keywords(keywords_text)
    except ValueError as error:
        raise DashboardError(str(error)) from None
    if find_dashboard(session, name) is not None:
        raise DashboardError(f'a dashboard named "{name}" already exists')
    dashboard = Dashboard(
        name=name, keywords=keywords, include_similar=include_similar, created_at=now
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


def delete_dashboard(session: Session, name: str) -> None:
    """Deletes the dashboard and its links to jobs (cascade), never the jobs themselves."""
    session.delete(get_dashboard(session, name))
    session.commit()

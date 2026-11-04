"""The jobs list: filter, sort and paginate in SQL (spec FR-22).

One query joins job + score + application and returns a single page, so the cost depends on the
page size rather than on how many jobs are stored. The sources of the jobs on that page come
from a second query (not one per row: the "N+1 queries" problem).
"""

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import ColumnElement, exists, func, or_
from sqlalchemy.orm import defer
from sqlmodel import Session, col, select

from app.api.schemas import JobPage, JobSummary
from app.models import Application, DashboardJob, Job, JobSourceLink, MatchScore
from app.scoring.types import Priority
from app.sources.base import link_rank

SortField = Literal["posted_at", "score", "company", "title", "first_seen_at", "status"]


@dataclass
class JobFilters:
    dashboard_id: int | None = None
    priorities: list[Priority] = field(default_factory=list)
    min_score: int | None = None
    max_score: int | None = None
    sources: list[str] = field(default_factory=list)
    statuses: list[str] = field(default_factory=list)
    remote: bool | None = None
    posted_after: datetime | None = None
    q: str | None = None
    include_closed: bool = False


def _like_pattern(text: str) -> str:
    """`%` and `_` in what the user typed are literal characters, not wildcards."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# What the user sees as the status: a job nobody touched has no application row, so it's "new".
STATUS = func.coalesce(col(Application.status), "new")

SORT_COLUMNS: dict[str, Any] = {
    "posted_at": col(Job.posted_at),
    "score": col(MatchScore.total),
    "company": func.lower(col(Job.company)),
    "title": func.lower(col(Job.title)),
    "first_seen_at": col(Job.first_seen_at),
    "status": STATUS,
}


def _conditions(f: JobFilters) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    if not f.include_closed:
        conditions.append(col(Job.closed_at).is_(None))
    if f.dashboard_id is not None:
        conditions.append(
            exists().where(
                DashboardJob.job_id == Job.id, DashboardJob.dashboard_id == f.dashboard_id
            )
        )
    if f.priorities:
        conditions.append(col(MatchScore.priority).in_([p.value for p in f.priorities]))
    if f.min_score is not None:
        conditions.append(col(MatchScore.total) >= f.min_score)
    if f.max_score is not None:
        conditions.append(col(MatchScore.total) <= f.max_score)
    if f.sources:
        conditions.append(
            exists().where(JobSourceLink.job_id == Job.id, col(JobSourceLink.source).in_(f.sources))
        )
    if f.statuses:
        conditions.append(STATUS.in_(f.statuses))
    if f.remote is not None:
        conditions.append(col(Job.remote) == f.remote)
    if f.posted_after is not None:
        conditions.append(col(Job.posted_at) >= f.posted_after)
    if f.q and f.q.strip():
        pattern = _like_pattern(f.q.strip())
        conditions.append(
            or_(
                *(
                    col(column).like(pattern, escape="\\")
                    for column in (Job.title, Job.company, Job.location, Job.description)
                )
            )
        )
    return conditions


def list_jobs(
    session: Session, filters: JobFilters, sort: str, page: int, page_size: int
) -> JobPage:
    """`sort` is a field name, with a leading "-" for descending (default "-posted_at")."""
    descending = sort.startswith("-")
    sort_column = SORT_COLUMNS[sort.lstrip("-")]
    ordering = sort_column.desc() if descending else sort_column.asc()
    # Jobs with no date or score go last either way, then newest id first, so pages are stable.
    order_by = [ordering.nulls_last(), col(Job.id).desc()]

    base = (
        select(Job.id)
        .outerjoin(MatchScore, col(MatchScore.job_id) == Job.id)
        .outerjoin(Application, col(Application.job_id) == Job.id)
        .where(*_conditions(filters))
    )
    total = session.exec(select(func.count()).select_from(base.subquery())).one()

    rows = session.exec(
        select(Job, MatchScore.total, MatchScore.priority, STATUS)
        .outerjoin(MatchScore, col(MatchScore.job_id) == Job.id)
        .outerjoin(Application, col(Application.job_id) == Job.id)
        .where(*_conditions(filters))
        .options(defer(Job.description))  # the page doesn't show it, and it's the big column
        .order_by(*order_by)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    links = _links_by_job(session, [job.id for job, *_ in rows if job.id is not None])
    items = [
        _summary(job, score, priority, status, links.get(job.id or 0, []))
        for job, score, priority, status in rows
    ]
    return JobPage(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        pages=max(1, math.ceil(total / page_size)),
    )


def _links_by_job(session: Session, job_ids: list[int]) -> dict[int, list[JobSourceLink]]:
    grouped: dict[int, list[JobSourceLink]] = {}
    if not job_ids:
        return grouped
    for link in session.exec(
        select(JobSourceLink)
        .where(col(JobSourceLink.job_id).in_(job_ids))
        .order_by(col(JobSourceLink.id))
    ):
        grouped.setdefault(link.job_id, []).append(link)
    return grouped


def primary_url(links: list[JobSourceLink]) -> str | None:
    """The listing to open: an open link before a closed one, the company's own board before a
    search API's redirect (LINK_RANK), then the earliest."""
    best = min(links, key=_url_order, default=None)
    return best.url if best else None


def _url_order(link: JobSourceLink) -> tuple[bool, int, int]:
    # Open first, unlike store.link_order (which picks whose *details* a job shows, and prefers a
    # closed board's full text over an open snippet): a closed listing's page is usually gone.
    return (link.closed_at is not None, link_rank(link.source), link.id or 0)


def _summary(
    job: Job, score: int | None, priority: str | None, status: str, links: list[JobSourceLink]
) -> JobSummary:
    assert job.id is not None
    return JobSummary(
        id=job.id,
        title=job.title,
        company=job.company,
        location=job.location,
        remote=job.remote,
        employment_type=job.employment_type,
        posted_at=job.posted_at,
        first_seen_at=job.first_seen_at,
        closed=job.closed_at is not None,
        sources=list(dict.fromkeys(link.source for link in links)),
        url=primary_url(links),
        score=score,
        priority=Priority(priority) if priority else None,
        status=status,  # type: ignore[arg-type]
    )

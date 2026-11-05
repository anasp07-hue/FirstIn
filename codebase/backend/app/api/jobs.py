"""/jobs: the jobs table, job detail, application status and manual add (spec FR-21 to FR-24)."""

from datetime import UTC, datetime
from typing import Annotated, get_args

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import StringConstraints, ValidationError
from sqlmodel import Session, col, select

from app.api.deps import ScorerDep, SessionDep
from app.api.job_queries import JobFilters, SortField, list_jobs
from app.api.schemas import (
    ApplicationOut,
    ApplicationPatch,
    DashboardRef,
    JobDetail,
    JobImport,
    JobImportOut,
    JobPage,
    Message,
    ScoreOut,
    SourceLinkOut,
)
from app.ingest.manual import import_listing, manual_listing
from app.ingest.refresh import utc_now
from app.models import Application, Dashboard, DashboardJob, Job, JobSourceLink, MatchScore
from app.scoring.types import Explanation, Priority

ShortText = Annotated[str, StringConstraints(max_length=50)]

router = APIRouter(prefix="/jobs", tags=["jobs"])
NOT_FOUND = {404: {"model": Message, "description": "No job with that id."}}
SORT_FIELDS = get_args(SortField)


@router.get("", summary="List jobs (filter, sort, paginate)")
def list_all(
    session: SessionDep,
    dashboard: Annotated[int | None, Query(description="Only jobs in this dashboard id.")] = None,
    priority: Annotated[
        list[Priority] | None, Query(description="Repeat to allow several.")
    ] = None,
    min_score: Annotated[int | None, Query(ge=0, le=100)] = None,
    max_score: Annotated[int | None, Query(ge=0, le=100)] = None,
    source: Annotated[
        list[ShortText] | None, Query(max_length=50, description="e.g. greenhouse; repeatable.")
    ] = None,
    app_status: Annotated[
        list[ShortText] | None,
        Query(
            alias="status", description="Application status; repeatable. Untouched jobs are 'new'."
        ),
    ] = None,
    remote: bool | None = None,
    posted_after: Annotated[
        datetime | None, Query(description="ISO 8601 date or datetime.")
    ] = None,
    q: Annotated[
        str | None,
        Query(max_length=200, description="Text in title, company, location or description."),
    ] = None,
    include_closed: Annotated[
        bool, Query(description="Also list jobs no source lists any more.")
    ] = False,
    sort: Annotated[
        str,
        Query(
            pattern=f"^-?({'|'.join(SORT_FIELDS)})$",
            description="A field, with a leading '-' for descending: " + ", ".join(SORT_FIELDS),
        ),
    ] = "-posted_at",
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> JobPage:
    if posted_after is not None and posted_after.tzinfo is None:
        posted_after = posted_after.replace(tzinfo=UTC)  # "2026-01-01" means midnight UTC
    filters = JobFilters(
        dashboard_id=dashboard,
        priorities=priority or [],
        min_score=min_score,
        max_score=max_score,
        sources=source or [],
        statuses=app_status or [],
        remote=remote,
        posted_after=posted_after,
        q=q,
        include_closed=include_closed,
    )
    return list_jobs(session, filters, sort, page, page_size)


def _application_out(application: Application | None) -> ApplicationOut:
    if application is None:
        return ApplicationOut(status="new", applied_at=None, notes="", updated_at=None)
    return ApplicationOut(
        status=application.status,  # type: ignore[arg-type]
        applied_at=application.applied_at,
        notes=application.notes,
        updated_at=application.updated_at,
    )


def _detail(session: Session, job: Job) -> JobDetail:
    assert job.id is not None
    links = list(
        session.exec(
            select(JobSourceLink)
            .where(JobSourceLink.job_id == job.id)
            .order_by(col(JobSourceLink.id))
        )
    )
    dashboards = session.exec(
        select(Dashboard.id, Dashboard.name)
        .join(DashboardJob, col(DashboardJob.dashboard_id) == Dashboard.id)
        .where(DashboardJob.job_id == job.id)
        .order_by(col(Dashboard.name))
    ).all()
    score = session.exec(select(MatchScore).where(MatchScore.job_id == job.id)).first()
    application = session.exec(select(Application).where(Application.job_id == job.id)).first()
    return JobDetail(
        id=job.id,
        title=job.title,
        company=job.company,
        location=job.location,
        remote=job.remote,
        employment_type=job.employment_type,
        salary_min=job.salary_min,
        salary_max=job.salary_max,
        salary_currency=job.salary_currency,
        description=job.description,
        posted_at=job.posted_at,
        first_seen_at=job.first_seen_at,
        closed_at=job.closed_at,
        links=[
            SourceLinkOut(
                source=link.source,
                board=link.board,
                url=link.url,
                closed=link.closed_at is not None,
            )
            for link in links
        ],
        dashboards=[DashboardRef(id=id_, name=name) for id_, name in dashboards if id_ is not None],
        score=_score_out(score),
        application=_application_out(application),
    )


def _score_out(score: MatchScore | None) -> ScoreOut | None:
    if score is None:
        return None
    return ScoreOut(
        total=score.total,
        priority=Priority(score.priority),
        semantic=score.semantic,
        keyword=score.keyword,
        requirements=score.requirements,
        scored_at=score.scored_at,
        explanation=Explanation.model_validate(score.explanation_json),
    )


def get_job_or_404(session: Session, job_id: int) -> Job:
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no job with id {job_id}")
    return job


@router.get("/{job_id}", summary="Job detail with the score breakdown", responses=NOT_FOUND)
def detail(job_id: int, session: SessionDep) -> JobDetail:
    return _detail(session, get_job_or_404(session, job_id))


@router.patch(
    "/{job_id}/application",
    summary="Update the application status and notes",
    responses=NOT_FOUND,
)
def update_application(job_id: int, body: ApplicationPatch, session: SessionDep) -> ApplicationOut:
    job = get_job_or_404(session, job_id)
    assert job.id is not None
    now = utc_now()
    application = session.exec(select(Application).where(Application.job_id == job.id)).first()
    if application is None:
        application = Application(job_id=job.id, updated_at=now)
    sent = body.model_fields_set
    if "status" in sent and body.status is not None:
        application.status = body.status
        if body.status == "applied" and application.applied_at is None and "applied_at" not in sent:
            application.applied_at = now
    if "applied_at" in sent:
        application.applied_at = body.applied_at
    if "notes" in sent and body.notes is not None:
        application.notes = body.notes
    application.updated_at = now
    session.add(application)
    session.commit()
    session.refresh(application)
    return _application_out(application)


@router.post(
    "/import",
    status_code=status.HTTP_201_CREATED,
    summary="Add a job by pasting its URL and description",
    description="Nothing is fetched from the URL; the text you paste is what's stored and scored.",
    responses={
        200: {"model": JobImportOut, "description": "This listing was already stored."},
        404: {"model": Message, "description": "No dashboard with that id."},
    },
)
def import_job(
    body: JobImport, response: Response, session: SessionDep, scorer: ScorerDep
) -> JobImportOut:
    if body.dashboard_id is not None and session.get(Dashboard, body.dashboard_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no dashboard with id {body.dashboard_id}")
    now = utc_now()
    try:
        listing = manual_listing(
            body.url, body.title, body.company, body.description, body.location, body.remote, now
        )
    except ValidationError as error:
        problems = "; ".join(e["msg"] for e in error.errors())
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problems) from None
    result = import_listing(session, listing, body.dashboard_id, now)
    if not result.created:
        response.status_code = status.HTTP_200_OK
    scoring = scorer()
    session.expire_all()  # the scorer wrote through another session
    return JobImportOut(
        job=_detail(session, result.job),
        created=result.created,
        attached=result.attached,
        scoring=scoring,
    )

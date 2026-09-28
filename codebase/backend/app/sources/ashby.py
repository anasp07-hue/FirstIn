"""Ashby job boards: https://developers.ashbyhq.com/docs/public-job-posting-api

GET api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true returns every
published job for one company. Quirks:
- `isRemote` is true even for some hybrid office jobs, so `workplaceType` ("Remote",
  "Hybrid", "OnSite") decides, and a hybrid/on-site job only counts as remote when one of its
  locations says so (e.g. a "Remote (US)" secondary location).
- Pay is a list of components (salary, equity, commission, ...), each with an interval; only
  a yearly "Salary" component is kept (interns are often paid per month).
- `employmentType` is CamelCase ("FullTime"), translated to the words other sources use.
- `isListed: false` jobs aren't meant to be shown publicly, so they're dropped.
"""

from datetime import UTC, datetime

from pydantic import AwareDatetime, BaseModel, ValidationError

from app.sources.base import Job, RawJob, SearchQuery, SourceError
from app.sources.http import PoliteHttp
from app.sources.text import html_to_text, join_locations, mentions_remote

API_URL = "https://api.ashbyhq.com/posting-api/job-board/{name}"
EMPLOYMENT_TYPES = {
    "FullTime": "Full-time",
    "PartTime": "Part-time",
    "Intern": "Internship",
    "Contract": "Contract",
    "Temporary": "Temporary",
}


class _SecondaryLocation(BaseModel):
    location: str | None = None


class _PayComponent(BaseModel):
    compensationType: str | None = None
    interval: str | None = None
    currencyCode: str | None = None
    minValue: float | None = None
    maxValue: float | None = None


class _Compensation(BaseModel):
    summaryComponents: list[_PayComponent] = []


class _AshbyJob(BaseModel):
    id: str
    title: str
    jobUrl: str
    location: str | None = None
    secondaryLocations: list[_SecondaryLocation] = []
    workplaceType: str | None = None
    isRemote: bool | None = None
    employmentType: str | None = None
    descriptionHtml: str | None = None
    publishedAt: AwareDatetime | None = None
    compensation: _Compensation | None = None


class _Board(BaseModel):
    jobs: list[dict]


class AshbySource:
    name = "ashby"

    def __init__(self, http: PoliteHttp, board: str, company: str) -> None:
        self.http = http
        self.board = board
        self.company = company
        self.label = f"{self.name}:{board}"

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        # No search API: the keyword is ignored here and applied later by the filters.
        body = self.http.get_json(
            API_URL.format(name=self.board), params={"includeCompensation": "true"}
        )
        try:
            board = _Board.model_validate(body)
        except ValidationError as error:
            raise SourceError(f"unexpected response shape from {self.label}") from error
        fetched_at = datetime.now(UTC)
        return [
            RawJob(
                source=self.name,
                board=self.board,
                company=self.company,
                payload=job,
                fetched_at=fetched_at,
            )
            for job in board.jobs
            if job.get("isListed", True) is not False
        ]

    def normalize(self, raw: RawJob) -> Job:
        job = _AshbyJob.model_validate(raw.payload)
        locations = [job.location, *(extra.location for extra in job.secondaryLocations)]
        salary = _yearly_salary(job.compensation)
        return Job(
            source=self.name,
            external_id=job.id,
            url=job.jobUrl,
            title=job.title.strip(),
            company=raw.company,
            location=join_locations(*locations),
            remote=_remote(job.workplaceType, job.isRemote, locations),
            employment_type=(
                EMPLOYMENT_TYPES.get(job.employmentType, job.employmentType)
                if job.employmentType
                else None
            ),
            salary_min=int(salary.minValue) if salary and salary.minValue else None,
            salary_max=int(salary.maxValue) if salary and salary.maxValue else None,
            salary_currency=salary.currencyCode if salary else None,
            description=html_to_text(job.descriptionHtml),
            posted_at=job.publishedAt.astimezone(UTC) if job.publishedAt else None,
        )


def _remote(
    workplace_type: str | None, is_remote: bool | None, locations: list[str | None]
) -> bool | None:
    if workplace_type == "Remote":
        return True
    if workplace_type in ("Hybrid", "OnSite"):
        return mentions_remote(*locations)
    return is_remote  # no workplaceType: fall back to the flag (may be None)


def _yearly_salary(compensation: _Compensation | None) -> _PayComponent | None:
    if compensation is None:
        return None
    for part in compensation.summaryComponents:
        if part.compensationType == "Salary" and part.interval == "1 YEAR":
            return part
    return None

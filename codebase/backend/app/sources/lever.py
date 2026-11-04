"""Lever job boards: https://github.com/lever/postings-api

GET api.lever.co/v0/postings/{company}?mode=json returns a JSON array of every open posting.
Quirks:
- `createdAt` is milliseconds since 1970 (epoch ms), not an ISO date.
- The description is split: `description` (intro), `lists` (sections such as "What you'll
  do", each with a heading and HTML bullets) and `additional` (closing text). We join all three.
- `workplaceType` is "remote", "hybrid", "onsite" or "unspecified".
- `salaryRange.interval` can be yearly or hourly; only yearly salaries are kept.
- Some companies are on the EU host (api.eu.lever.co); not supported until a board needs it.
"""

from datetime import UTC, datetime

from pydantic import BaseModel, TypeAdapter, ValidationError

from app.sources.base import Listing, RawJob, SearchQuery, SourceError, payload_id
from app.sources.http import PoliteHttp
from app.sources.job_type import classify_job_type
from app.sources.text import html_to_text, join_locations, mentions_remote

API_URL = "https://api.lever.co/v0/postings/{company}"
YEARLY = "per-year-salary"


class _Categories(BaseModel):
    location: str | None = None
    allLocations: list[str] = []
    commitment: str | None = None


class _Section(BaseModel):
    text: str = ""
    content: str = ""


class _Salary(BaseModel):
    currency: str | None = None
    interval: str | None = None
    # Floats: hourly rates have cents (18.5), and an int here would fail the whole job.
    min: float | None = None
    max: float | None = None


class _LeverJob(BaseModel):
    id: str
    text: str
    hostedUrl: str
    createdAt: int | None = None
    categories: _Categories = _Categories()
    workplaceType: str | None = None
    description: str = ""
    lists: list[_Section] = []
    additional: str = ""
    salaryRange: _Salary | None = None


_POSTINGS = TypeAdapter(list[dict])


class LeverSource:
    name = "lever"
    full_listing = True  # the board API returns every open job

    def __init__(self, http: PoliteHttp, board: str, company: str) -> None:
        self.http = http
        self.board = board
        self.company = company
        self.label = f"{self.name}:{board}"

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        # No search API: the keyword is ignored here and applied later by the filters.
        body = self.http.get_json(API_URL.format(company=self.board), params={"mode": "json"})
        try:
            postings = _POSTINGS.validate_python(body)
        except ValidationError as error:
            raise SourceError(f"unexpected response shape from {self.label}") from error
        fetched_at = datetime.now(UTC)
        return [
            RawJob(
                source=self.name,
                board=self.board,
                company=self.company,
                payload=posting,
                fetched_at=fetched_at,
            )
            for posting in postings
        ]

    def external_id(self, raw: RawJob) -> str:
        return payload_id(raw.payload)

    def normalize(self, raw: RawJob) -> Listing:
        job = _LeverJob.model_validate(raw.payload)
        locations = job.categories.allLocations or [job.categories.location]
        salary = job.salaryRange if job.salaryRange and job.salaryRange.interval == YEARLY else None
        return Listing(
            source=self.name,
            board=raw.board,
            external_id=job.id,
            url=job.hostedUrl,
            title=job.text.strip(),
            company=raw.company,
            location=join_locations(*locations),
            remote=_remote(job.workplaceType, locations),
            employment_type=classify_job_type(job.text, job.categories.commitment),
            salary_min=_whole(salary.min) if salary else None,
            salary_max=_whole(salary.max) if salary else None,
            salary_currency=salary.currency if salary else None,
            description=_description(job),
            posted_at=(
                datetime.fromtimestamp(job.createdAt / 1000, UTC) if job.createdAt else None
            ),
        )


def _remote(workplace_type: str | None, locations: list[str | None]) -> bool | None:
    if workplace_type == "remote":
        return True
    if workplace_type in ("hybrid", "onsite"):
        # A hybrid job can still list a remote option as one of its locations.
        return mentions_remote(*locations)
    return True if mentions_remote(*locations) else None  # "unspecified" or missing


def _description(job: _LeverJob) -> str:
    parts = [html_to_text(job.description)]
    for section in job.lists:
        parts.append(section.text.strip())
        parts.append(html_to_text(section.content))
    parts.append(html_to_text(job.additional))
    return "\n\n".join(part for part in parts if part)


def _whole(amount: float | None) -> int | None:
    return round(amount) if amount is not None else None

"""Greenhouse job boards: https://developers.greenhouse.io/job-board.html

GET boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true returns every open job for one
company. Quirks:
- `content` is HTML escaped as entities (`&lt;p&gt;`), so it's unescaped before stripping tags.
- There's no remote flag; we only know a job is remote when its location says so.
- No salary or job-type fields (pay ranges, when present, are inside the description text).
- `first_published` is the posting date; `updated_at` changes on every edit, so it's a fallback.
"""

from datetime import UTC, datetime

from pydantic import AwareDatetime, BaseModel, ValidationError

from app.sources.base import Listing, RawJob, SearchQuery, SourceError, payload_id
from app.sources.http import PoliteHttp
from app.sources.job_type import classify_job_type
from app.sources.text import html_to_text, join_locations, mentions_remote

API_URL = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs"


# Only the fields we read. Unknown fields are ignored (Pydantic's default), because we don't
# control this API and new fields must not break us; missing required ones fail loudly.
class _Location(BaseModel):
    name: str | None = None


class _GreenhouseJob(BaseModel):
    id: int
    title: str
    absolute_url: str
    location: _Location | None = None
    content: str | None = None
    first_published: AwareDatetime | None = None
    updated_at: AwareDatetime | None = None


class _Board(BaseModel):
    jobs: list[dict]


class GreenhouseSource:
    name = "greenhouse"
    full_listing = True  # the board API returns every open job

    def __init__(self, http: PoliteHttp, board: str, company: str) -> None:
        self.http = http
        self.board = board
        self.company = company
        self.label = f"{self.name}:{board}"

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        # No search API: the keyword is ignored here and applied later by the filters.
        body = self.http.get_json(API_URL.format(token=self.board), params={"content": "true"})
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
        ]

    def external_id(self, raw: RawJob) -> str:
        return payload_id(raw.payload)

    def normalize(self, raw: RawJob) -> Listing:
        job = _GreenhouseJob.model_validate(raw.payload)
        location = job.location.name if job.location else None
        posted_at = job.first_published or job.updated_at
        return Listing(
            source=self.name,
            board=raw.board,
            external_id=str(job.id),
            url=job.absolute_url,
            title=job.title.strip(),
            company=raw.company,
            location=join_locations(location),
            remote=True if mentions_remote(location) else None,
            employment_type=classify_job_type(job.title, None),  # no type field
            salary_min=None,
            salary_max=None,
            salary_currency=None,
            description=html_to_text(job.content, escaped=True),
            posted_at=posted_at.astimezone(UTC) if posted_at else None,
        )

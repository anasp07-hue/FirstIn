"""Workable job boards, through the public widget API.

GET apply.workable.com/api/v1/widget/accounts/{account}?details=true returns every open job of
one company, descriptions included, in one response. It's the API behind Workable's embeddable
jobs widget: public and needs no key, but **undocumented**, so it can change without notice
(Workable's documented API needs the company's own token). Quirks:
- Jobs have a `shortcode` (e.g. "81B46579FE"), not an `id`.
- `published_on` is a date with no time; it's the latest publish date, so a reposted job looks
  new (`created_at` can be years older).
- `telecommuting` is a plain remote yes/no flag.
- `locations` entries often have a blank or null city ("", None), sometimes only a country.
- `employment_type` can be "" (general "Join us" applications).
- No salary fields. An unknown account is an HTTP 404.
"""

from datetime import UTC, date, datetime, time

from pydantic import BaseModel, ValidationError

from app.sources.base import Listing, RawJob, SearchQuery, SourceError, payload_id
from app.sources.http import PoliteHttp
from app.sources.job_type import classify_job_type
from app.sources.text import html_to_text, join_locations, mentions_remote

API_URL = "https://apply.workable.com/api/v1/widget/accounts/{account}"
ID_FIELD = "shortcode"


class _Location(BaseModel):
    city: str | None = None
    region: str | None = None
    country: str | None = None


class _WorkableJob(BaseModel):
    shortcode: str
    title: str
    url: str
    employment_type: str | None = None
    telecommuting: bool = False
    published_on: date | None = None
    city: str | None = None
    state: str | None = None
    country: str | None = None
    locations: list[_Location] = []
    description: str = ""


class _Account(BaseModel):
    jobs: list[dict]


class WorkableSource:
    name = "workable"
    full_listing = True  # the widget API returns every open job

    def __init__(self, http: PoliteHttp, board: str, company: str) -> None:
        self.http = http
        self.board = board
        self.company = company
        self.label = f"{self.name}:{board}"

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        # No search API: the keyword is ignored here and applied later by the filters.
        body = self.http.get_json(API_URL.format(account=self.board), params={"details": "true"})
        try:
            account = _Account.model_validate(body)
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
            for job in account.jobs
        ]

    def external_id(self, raw: RawJob) -> str:
        return payload_id(raw.payload, ID_FIELD)

    def normalize(self, raw: RawJob) -> Listing:
        job = _WorkableJob.model_validate(raw.payload)
        places = job.locations or [_Location(city=job.city, region=job.state, country=job.country)]
        locations = [_place(place) for place in places]
        return Listing(
            source=self.name,
            board=raw.board,
            external_id=job.shortcode,
            url=job.url,
            title=job.title.strip(),
            company=raw.company,
            location=join_locations(*locations),
            remote=job.telecommuting or mentions_remote(job.title, *locations),
            employment_type=classify_job_type(job.title, job.employment_type or None),
            salary_min=None,
            salary_max=None,
            salary_currency=None,
            description=html_to_text(job.description),
            posted_at=(
                datetime.combine(job.published_on, time(), UTC) if job.published_on else None
            ),
        )


def _place(location: _Location) -> str:
    """One place as "Athens, Attica, Greece", leaving out blank parts."""
    parts = (location.city, location.region, location.country)
    return ", ".join(part.strip() for part in parts if part and part.strip())

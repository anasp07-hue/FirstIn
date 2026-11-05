"""The Muse's public jobs API: https://www.themuse.com/developers/api/v2

    GET www.themuse.com/api/public/jobs?page=N&category=...&level=...&location=...

No key needed (500 requests an hour; MUSE_API_KEY raises it to 3,600). It has **no keyword
parameter**: it lists jobs by category, level and location, so the keywords are matched locally,
like a company board. It runs only once `sources.muse.categories` or `levels` are set; reading
every job on the site would take hours.

Quirks (checked against live responses, 2026-11-03):
- Results come in its own order ("intelligently sorted"; `descending=true` doesn't sort by
  date either), so paging can't stop at the since-date. Every page up to `max_pages` is read,
  and the local filters drop old jobs. A capped read is marked incomplete.
- Pages start at 0, 20 jobs each; `page_count` says how many there are.
- `contents` is the full description in HTML; `refs.landing_page` is the job's page on
  themuse.com, which is also the link back The Muse's API terms ask for.
- `locations` are "City, ST" or "Flexible / Remote"; `levels` say "Internship", which is the
  only one that's also a job type (the others are seniority).
"""

import json
from datetime import UTC, datetime
from typing import Any

from pydantic import AwareDatetime, BaseModel, ValidationError

from app.config import MuseConfig
from app.sources.base import (
    FetchIncomplete,
    Listing,
    RawJob,
    SearchQuery,
    SourceError,
    SourceSkipped,
    payload_id,
)
from app.sources.http import PoliteHttp
from app.sources.job_type import classify_job_type
from app.sources.search import dedupe_key, stop_partway
from app.sources.text import html_to_text, join_locations, mentions_remote

API_URL = "https://www.themuse.com/api/public/jobs"


class _Page(BaseModel):
    results: list[dict[str, Any]]
    page_count: int = 0


class _Named(BaseModel):
    name: str = ""


class _Refs(BaseModel):
    landing_page: str


class _Job(BaseModel):
    id: int | str
    name: str
    contents: str = ""
    publication_date: AwareDatetime | None = None
    refs: _Refs
    company: _Named = _Named()
    locations: list[_Named] = []
    levels: list[_Named] = []


class MuseSource:
    name = "muse"
    full_listing = False
    budget = None  # no quota worth counting: 500 requests an hour, at 1 a second
    max_keywords = None  # it sends no keywords; they're all matched locally

    def __init__(self, http: PoliteHttp, config: MuseConfig, api_key: str | None) -> None:
        self.http = http
        self.config = config
        self.board = "all"
        self.label = f"{self.name}:{self.board}"
        self.search_settings = json.dumps(
            {
                "categories": sorted(config.categories),
                "levels": sorted(config.levels),
                "locations": sorted(config.locations),
            }
        )
        self._api_key = api_key

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        if not self.config.enabled:
            raise SourceSkipped("turned off in config.yaml (sources.muse.enabled)")
        if not (self.config.categories or self.config.levels):
            raise SourceSkipped("set sources.muse.categories or levels in config.yaml")
        fetched_at = datetime.now(UTC)
        raws: dict[str, RawJob] = {}
        page, page_count = 0, 1
        while page < min(page_count, self.config.max_pages):
            try:
                body = self._page(page)
            except SourceError as error:
                done = f"{page} of {page_count} pages"
                raise stop_partway(list(raws.values()), error, page > 0, done) from None
            page_count = body.page_count
            for result in body.results:
                raw = RawJob(
                    source=self.name, board=self.board, company="", payload=result,
                    fetched_at=fetched_at,
                )  # fmt: skip
                raws.setdefault(dedupe_key(result), raw)
            page += 1
        if page_count > self.config.max_pages:
            raise FetchIncomplete(
                list(raws.values()),
                f"read {self.config.max_pages} of {page_count} pages "
                "(raise sources.muse.max_pages to read more)",
            )
        return list(raws.values())

    def _page(self, page: int) -> _Page:
        params: dict[str, str | list[str]] = {"page": str(page)}
        if self.config.categories:
            params["category"] = list(self.config.categories)
        if self.config.levels:
            params["level"] = list(self.config.levels)
        if self.config.locations:
            params["location"] = list(self.config.locations)
        if self._api_key:
            params["api_key"] = self._api_key
        body = self.http.get_json(API_URL, params=params)
        try:
            return _Page.model_validate(body)
        except ValidationError as error:
            raise SourceError(f"unexpected response shape from {self.label}") from error

    def external_id(self, raw: RawJob) -> str:
        return payload_id(raw.payload)

    def normalize(self, raw: RawJob) -> Listing:
        job = _Job.model_validate(raw.payload)
        company = job.company.name.strip()
        if not company:
            raise ValueError("job has no company")
        names = [location.name for location in job.locations]
        location = join_locations(*names)
        title = html_to_text(job.name)
        intern = any(level.name.strip().lower() == "internship" for level in job.levels)
        return Listing(
            source=self.name,
            board=raw.board,
            external_id=payload_id(raw.payload),
            url=job.refs.landing_page,
            title=title,
            company=company,
            location=location,
            remote=True if mentions_remote(*names) else None,
            employment_type=classify_job_type(title, "intern" if intern else None),
            salary_min=None,
            salary_max=None,
            salary_currency=None,
            description=html_to_text(job.contents),
            posted_at=job.publication_date.astimezone(UTC) if job.publication_date else None,
        )

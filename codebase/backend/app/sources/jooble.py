"""Jooble's job search API: https://help.jooble.org/en/support/solutions/articles/60001448238

    POST jooble.org/api/{key}   {"keywords", "location", "page", "ResultOnPage"}
    -> {"totalCount", "jobs": [{id, title, company, location, snippet, salary, type, link,
                                updated, source}]}

A search API (ADR 0026), with two things to be careful about:
- **The key is in the URL path.** PoliteHttp scrubs it from every error, and nothing here puts
  the URL in a message.
- **The free key allows 500 calls in its whole lifetime.** So the budget has a lifetime cap as
  well as a daily one, and the defaults search only your first few keywords, one page each.

Quirks (checked against a live response, 2026-11-03):
- There's no date filter, and results come by relevance, so the since-date isn't sent; the
  local filters drop old jobs.
- `snippet` is a short HTML excerpt with `<b>` around the matched words; a company board's copy
  of the same job owns its details (LINK_RANK in base.py).
- `updated` is a local time without a zone ("2026-11-02T12:21:04.2000000"); it's read as UTC.
- `location` is "City, ST" without the country; config's `country` is added so country filters
  match. `salary` is free text ("$104k - $166k", "$35 per hour") and is dropped.
- `link` goes through jooble.org/away/... to the posting.
"""

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ValidationError

from app.config import JoobleConfig
from app.sources.base import (
    BudgetSpent,
    Listing,
    RawJob,
    SearchQuery,
    SourceError,
    SourceSkipped,
    payload_id,
)
from app.sources.budget import CallBudget
from app.sources.http import PoliteHttp
from app.sources.job_type import classify_job_type
from app.sources.search import dedupe_key, server_query, stop_partway
from app.sources.text import contains_phrase, html_to_text, mentions_remote

API_URL = "https://jooble.org/api/{key}"
PAGE_SIZE = 50


class _Page(BaseModel):
    jobs: list[dict[str, Any]]


class _Job(BaseModel):
    id: int | str
    title: str
    link: str
    company: str = ""
    location: str = ""
    snippet: str = ""
    type: str = ""
    updated: datetime | None = None


class JoobleSource:
    name = "jooble"
    full_listing = False

    def __init__(
        self,
        http: PoliteHttp,
        config: JoobleConfig,
        api_key: str | None,
        budget: CallBudget | None,
    ) -> None:
        self.http = http
        self.config = config
        self.board = "all"  # fixed: a job's board must never change
        self.label = f"{self.name}:{self.board}"
        self.search_settings = (
            f"location={config.location.strip().casefold()} max_pages={config.max_pages}"
        )
        self.max_keywords: int | None = config.max_keywords
        self.budget = budget
        self._api_key = api_key

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        if not self.config.enabled:
            raise SourceSkipped("turned off in config.yaml (sources.jooble.enabled)")
        if not self._api_key:
            raise SourceSkipped("no JOOBLE_API_KEY in .env")
        keywords = query.keywords[: self.config.max_keywords]
        fetched_at = datetime.now(UTC)
        raws: dict[str, RawJob] = {}
        succeeded = False
        for done, keyword in enumerate(keywords):
            for page in range(1, self.config.max_pages + 1):
                try:
                    jobs = self._page(server_query(keyword, query.job_types), page)
                except (BudgetSpent, SourceError) as error:
                    progress = f"{done} of {len(keywords)} keywords"
                    raise stop_partway(list(raws.values()), error, succeeded, progress) from None
                succeeded = True
                for job in jobs:
                    raw = RawJob(
                        source=self.name, board=self.board, company="", payload=job,
                        fetched_at=fetched_at,
                    )  # fmt: skip
                    raws.setdefault(dedupe_key(job), raw)
                if len(jobs) < PAGE_SIZE:
                    break
        return list(raws.values())

    def _page(self, keyword: str, page: int) -> list[dict[str, Any]]:
        assert self._api_key
        body = self.http.post_json(
            API_URL.format(key=self._api_key),
            {
                "keywords": keyword,
                "location": self.config.location,
                "page": str(page),
                "ResultOnPage": str(PAGE_SIZE),
            },
            budget=self.budget,
        )
        try:
            return _Page.model_validate(body).jobs
        except ValidationError as error:
            raise SourceError(f"unexpected response shape from {self.label}") from error

    def external_id(self, raw: RawJob) -> str:
        return payload_id(raw.payload)

    def normalize(self, raw: RawJob) -> Listing:
        job = _Job.model_validate(raw.payload)
        company = job.company.strip()
        if not company:
            raise ValueError("job has no company")  # without one, dedupe can't work
        title = html_to_text(job.title)
        location = self._location(job.location)
        updated = job.updated
        if updated is not None:
            updated = (
                updated.replace(tzinfo=UTC) if updated.tzinfo is None else updated
            ).astimezone(UTC)
        return Listing(
            source=self.name,
            board=raw.board,
            external_id=payload_id(raw.payload),
            url=job.link,
            title=title,
            company=company,
            location=location,
            remote=True if mentions_remote(title, location) else None,
            employment_type=classify_job_type(title, job.type or None),
            salary_min=None,
            salary_max=None,
            salary_currency=None,
            description=html_to_text(job.snippet),
            posted_at=updated,
        )

    def _location(self, location: str) -> str | None:
        location, country = html_to_text(location), self.config.country.strip()
        if not location:
            return None
        if country and not contains_phrase(location, country):
            return f"{location}, {country}"
        return location

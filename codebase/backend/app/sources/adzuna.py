"""Adzuna's job search API: https://developer.adzuna.com/docs/search

    GET api.adzuna.com/v1/api/jobs/{country}/search/{page}
        ?app_id&app_key&title_only=<keyword>&max_days_old=N&sort_by=date&results_per_page=50

A search API, not a company board (ADR 0026): the keyword goes to the server, results are a
slice (so `full_listing = False` and jobs close by age), and every request counts against the
key's quota (25 a minute, 250 a day), so the adapter has a call budget and Adzuna gets its own
2.5 s gap between requests (app/sources/http.py).

One query per keyword: `what_or` would OR single words ("software engineer" -> software OR
engineer) and flood the pages. `title_only` keeps it to titles, as the local filter does (it
matches all the words, in any order; the local filter then keeps exact phrases). Excluded words
stay local: `what_exclude` also looks in descriptions.

Quirks (checked against a live response, 2026-11-03):
- `description` is a ~500-character snippet, so these jobs score on little text, and a company
  board's copy of the same job owns its details (LINK_RANK in base.py).
- `location.display_name` has no state ("Redmond, King County"); `location.area` does
  (["US", "Washington", "King County", "Redmond"]), so the location is built from it.
- Most salaries are Adzuna's own estimates (`salary_is_predicted: "1"`); those are dropped.
- `redirect_url` goes through adzuna.com and carries the app_id as a tracking parameter. That's
  Adzuna's intended click tracking, and the app_id isn't the secret (app_key is).
- Adzuna's terms ask for "Adzuna" (linked to adzuna.com) on every advert shown; the dashboard
  shows "via Adzuna" on these jobs.
"""

import logging
import math
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import AwareDatetime, BaseModel, ValidationError

from app.config import AdzunaConfig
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
from app.sources.text import html_to_text, mentions_remote

log = logging.getLogger(__name__)

COUNTY = re.compile(r"\b(county|parish|borough)$", re.IGNORECASE)
API_URL = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"
PAGE_SIZE = 50  # the most Adzuna returns per page
# Salaries are in the country's currency; an unknown country's salaries are dropped.
CURRENCIES = {
    "us": "USD", "gb": "GBP", "ca": "CAD", "au": "AUD", "nz": "NZD", "in": "INR", "sg": "SGD",
    "za": "ZAR", "br": "BRL", "mx": "MXN", "ch": "CHF", "pl": "PLN",
    "at": "EUR", "be": "EUR", "de": "EUR", "es": "EUR", "fr": "EUR", "it": "EUR", "nl": "EUR",
}  # fmt: skip


class _Page(BaseModel):
    results: list[dict[str, Any]]


class _Named(BaseModel):
    display_name: str | None = None


class _Location(BaseModel):
    display_name: str | None = None
    area: list[str] = []


class _Job(BaseModel):
    id: str
    title: str
    redirect_url: str
    created: AwareDatetime | None = None
    description: str = ""
    company: _Named = _Named()
    location: _Location = _Location()
    salary_min: float | None = None
    salary_max: float | None = None
    salary_is_predicted: str | int | bool | None = None
    contract_time: str | None = None  # full_time / part_time
    contract_type: str | None = None  # permanent / contract


class AdzunaSource:
    name = "adzuna"
    full_listing = False

    def __init__(
        self,
        http: PoliteHttp,
        config: AdzunaConfig,
        app_id: str | None,
        app_key: str | None,
        budget: CallBudget | None,
    ) -> None:
        self.http = http
        self.config = config
        self.board = config.country  # fixed: a job's board must never change
        self.label = f"{self.name}:{self.board}"
        self.search_settings = f"country={config.country} max_pages={config.max_pages}"
        self.max_keywords: int | None = config.max_keywords
        self.budget = budget
        self._app_id, self._app_key = app_id, app_key

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        if not self.config.enabled:
            raise SourceSkipped("turned off in config.yaml (sources.adzuna.enabled)")
        if not (self._app_id and self._app_key):
            raise SourceSkipped("no ADZUNA_APP_ID / ADZUNA_APP_KEY in .env")
        keywords = query.keywords[: self.config.max_keywords]
        fetched_at = datetime.now(UTC)
        raws: dict[str, RawJob] = {}  # by id: two keywords can find the same job
        succeeded = False
        for done, keyword in enumerate(keywords):
            for page in range(1, self.config.max_pages + 1):
                try:
                    text = server_query(keyword, query.job_types)
                    results = self._page(text, page, query.since, fetched_at)
                except (BudgetSpent, SourceError) as error:
                    progress = f"{done} of {len(keywords)} keywords"
                    raise stop_partway(list(raws.values()), error, succeeded, progress) from None
                succeeded = True
                for result in results:
                    raw = RawJob(
                        source=self.name, board=self.board, company="", payload=result,
                        fetched_at=fetched_at,
                    )  # fmt: skip
                    raws.setdefault(dedupe_key(result), raw)
                if len(results) < PAGE_SIZE:
                    break
            else:
                # Newest first, so what's left out is older; searching again wouldn't reach it
                # either. Raise sources.adzuna.max_pages for more.
                log.warning(
                    "%s: %r has more than %d pages of results; kept the newest",
                    self.label,
                    keyword,
                    self.config.max_pages,
                )
        return list(raws.values())

    def _page(
        self, keyword: str, page: int, since: datetime | None, now: datetime
    ) -> list[dict[str, Any]]:
        assert self._app_id and self._app_key
        params = {
            "app_id": self._app_id,
            "app_key": self._app_key,
            "title_only": keyword,
            "results_per_page": str(PAGE_SIZE),
            "sort_by": "date",
            "content-type": "application/json",
        }
        if since is not None:
            params["max_days_old"] = str(max_days_old(since, now))
        url = API_URL.format(country=self.config.country, page=page)
        body = self.http.get_json(url, params=params, budget=self.budget)
        try:
            return _Page.model_validate(body).results
        except ValidationError as error:
            raise SourceError(f"unexpected response shape from {self.label}") from error

    def external_id(self, raw: RawJob) -> str:
        return payload_id(raw.payload)

    def normalize(self, raw: RawJob) -> Listing:
        job = _Job.model_validate(raw.payload)
        company = (job.company.display_name or "").strip()
        if not company:
            raise ValueError("job has no company")  # without one, dedupe can't work
        location = _location(job.location)
        title = html_to_text(job.title)
        salary_min, salary_max, currency = self._salary(job)
        return Listing(
            source=self.name,
            board=raw.board,
            external_id=job.id,
            url=job.redirect_url,
            title=title,
            company=company,
            location=location,
            remote=True if mentions_remote(title, location) else None,
            employment_type=classify_job_type(title, _job_type(job)),
            salary_min=salary_min,
            salary_max=salary_max,
            salary_currency=currency,
            description=html_to_text(job.description),
            posted_at=job.created.astimezone(UTC) if job.created else None,
        )

    def _salary(self, job: _Job) -> tuple[int | None, int | None, str | None]:
        currency = CURRENCIES.get(self.config.country)
        predicted = str(job.salary_is_predicted).strip().lower() in ("1", "true")
        if predicted or currency is None or (job.salary_min is None and job.salary_max is None):
            return None, None, None
        as_int = lambda value: round(value) if value is not None else None  # noqa: E731
        return as_int(job.salary_min), as_int(job.salary_max), currency


def max_days_old(since: datetime, now: datetime) -> int:
    """Adzuna's date filter is in whole days, so round up: never ask for less than `since`."""
    return max(1, math.ceil((now - since) / timedelta(days=1)))


def _location(location: _Location) -> str | None:
    """The place, its state and its country, without the county: "Redmond, Washington, US" from
    area ["US", "Washington", "King County", "Redmond"]. Falls back to display_name."""
    area = [part.strip() for part in location.area if part and part.strip()]
    if area:
        place = area[-1] if len(area) >= 3 and not COUNTY.search(area[-1]) else None
        parts = ([place] if place else []) + area[1:2] + area[:1]
        return ", ".join(dict.fromkeys(parts))
    return (location.display_name or "").strip() or None


def _job_type(job: _Job) -> str | None:
    """Adzuna's two fields as one label: a contract first, then part-time, else what it says
    ("permanent" alone would hide "part_time")."""
    if (job.contract_type or "").lower() == "contract":
        return "contract"
    if (job.contract_time or "").lower() == "part_time":
        return "part_time"
    return job.contract_time or job.contract_type

"""Himalayas: himalayas.app's remote-job search API (Stage 9c, ADR 0028).

GET himalayas.app/jobs/api/search?q=<keyword>&sort=recent&page=N returns 20 remote jobs a page.
Its full feed (`/jobs/api`) has over 100,000 jobs at 20 a request, so this searches instead, like
the search APIs (ADR 0026): one search per keyword, a since-date, and jobs close by age, not by
being missing. No key is needed; keyless callers share one public allowance, and a free key
(HIMALAYAS_API_KEY, sent as `Authorization: Bearer`) gives you your own. A 429 is retried after
its Retry-After (PoliteHttp); if a later page still fails, what was found is kept (incomplete).

Its terms: use `applicationLink` unchanged for applying, show a visible link to Himalayas as the
source, show the jobs only in your own app, and drop them once they expire. So a job's link is
`applicationLink` (the job's Himalayas page), the dashboard shows "via Himalayas", and expired
jobs are left out here (stored ones close by age). Quirks:
- `guid` (the job's Himalayas URL) is the id.
- `pubDate` is when the job was last *updated*, in Unix seconds; it's used as the posted date.
- `sort=recent` is roughly newest first, not strictly, so a page stops the search only when all
  of it is older than the since-date.
- `locationRestrictions` lists countries the job is open to; empty = anywhere.
- Salaries come with a `salaryPeriod`; only annual ones are kept.
"""

import json
import logging
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ValidationError

from app.config import HimalayasConfig
from app.sources.base import (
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
from app.sources.text import html_to_text, join_locations

log = logging.getLogger(__name__)

API_URL = "https://himalayas.app/jobs/api/search"
PAGE_SIZE = 20
MIN_YEARLY_SALARY = 10_000  # below this, an unlabelled salary is hourly or monthly
ID_FIELD = "guid"
# search.job_types -> Himalayas' employment_type. Sent only for a search of exactly one type.
EMPLOYMENT_TYPES = {
    "internship": "Intern",
    "full-time": "Full Time",
    "part-time": "Part Time",
    "contract": "Contractor",
}


class _HimalayasJob(BaseModel):
    guid: str
    title: str
    companyName: str  # noqa: N815 (the API's name)
    employmentType: str | None = None  # noqa: N815
    minSalary: float | None = None  # noqa: N815
    maxSalary: float | None = None  # noqa: N815
    salaryPeriod: str | None = None  # noqa: N815
    currency: str | None = None
    locationRestrictions: list[str] = []  # noqa: N815
    description: str = ""
    pubDate: int  # noqa: N815
    applicationLink: str  # noqa: N815


class _Page(BaseModel):
    jobs: list[dict[str, Any]]


class HimalayasSource:
    name = "himalayas"
    board = "all"
    label = "himalayas:all"
    full_listing = False
    budget = None  # nothing to count: the public allowance isn't published, and 429s are handled

    def __init__(self, http: PoliteHttp, config: HimalayasConfig, api_key: str | None) -> None:
        self.http = http
        self.config = config
        self.search_settings = json.dumps({"max_pages": config.max_pages})
        self.max_keywords: int | None = config.max_keywords
        self._api_key = api_key

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        if not self.config.enabled:
            raise SourceSkipped("turned off in config.yaml (sources.himalayas.enabled)")
        keywords = query.keywords[: self.config.max_keywords]
        fetched_at = datetime.now(UTC)
        raws: dict[str, RawJob] = {}  # by id: two keywords can find the same job
        succeeded = False
        for done, keyword in enumerate(keywords):
            for page in range(1, self.config.max_pages + 1):
                try:
                    jobs = self._page(keyword, query.job_types, page)
                except SourceError as error:
                    progress = f"{done} of {len(keywords)} keywords"
                    raise stop_partway(list(raws.values()), error, succeeded, progress) from None
                succeeded = True
                for job in jobs:
                    if _expired(job, fetched_at):
                        continue
                    raw = RawJob(
                        source=self.name, board=self.board, company="", payload=job,
                        fetched_at=fetched_at,
                    )  # fmt: skip
                    raws.setdefault(dedupe_key(job, ID_FIELD), raw)
                if len(jobs) < PAGE_SIZE or _all_older(jobs, query.since):
                    break
        return list(raws.values())

    def _page(self, keyword: str, job_types: list[str], page: int) -> list[dict[str, Any]]:
        params = {"q": keyword, "sort": "recent", "page": str(page)}
        if len(job_types) == 1 and job_types[0] in EMPLOYMENT_TYPES:
            params["employment_type"] = EMPLOYMENT_TYPES[job_types[0]]
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else None
        body = self.http.get_json(API_URL, params=params, headers=headers)
        try:
            return _Page.model_validate(body).jobs
        except ValidationError:
            raise SourceError(f"unexpected response shape from {self.label}") from None

    def external_id(self, raw: RawJob) -> str:
        return payload_id(raw.payload, ID_FIELD)

    def normalize(self, raw: RawJob) -> Listing:
        job = _HimalayasJob.model_validate(raw.payload)
        # No period means annual (the API's default), but an unlabelled 150 isn't a yearly salary.
        annual = (
            job.salaryPeriod in (None, "annual")
            and job.currency is not None
            and (job.minSalary or job.maxSalary or 0) >= MIN_YEARLY_SALARY
        )
        return Listing(
            source=self.name,
            board=self.board,
            external_id=job.guid,
            url=job.applicationLink,
            title=job.title.strip(),
            company=job.companyName.strip(),
            location=join_locations(*job.locationRestrictions),
            remote=True,
            employment_type=classify_job_type(job.title, job.employmentType),
            salary_min=_whole(job.minSalary) if annual else None,
            salary_max=_whole(job.maxSalary) if annual else None,
            salary_currency=job.currency if annual else None,
            description=html_to_text(job.description),
            posted_at=datetime.fromtimestamp(job.pubDate, UTC),
        )


def _whole(value: float | None) -> int | None:
    return round(value) if value is not None else None


def _expired(job: dict[str, Any], now: datetime) -> bool:
    expiry = job.get("expiryDate")
    return isinstance(expiry, int | float) and expiry < now.timestamp()


def _all_older(jobs: list[dict[str, Any]], since: datetime | None) -> bool:
    """True if every job on the page was last updated before `since` (the order is only roughly
    newest first, so one old job doesn't mean the rest are)."""
    if since is None:
        return False
    stamps = [job.get("pubDate") for job in jobs]
    return all(isinstance(stamp, int | float) and stamp < since.timestamp() for stamp in stamps)

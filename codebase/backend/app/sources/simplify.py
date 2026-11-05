"""SimplifyJobs: the community internship and new-grad lists on GitHub (Stage 9d, ADR 0029).

Each repo (e.g. github.com/SimplifyJobs/Summer2027-Internships) keeps every job it has ever
listed in `.github/scripts/listings.json`, the structured file its README tables are made from.
That file is read instead of the README: no Markdown or HTML parsing. One request per list, no
key, from raw.githubusercontent.com. The repos have no license file; the data is only read for
your own search and each job shows "via SimplifyJobs".

The file has every job, open or not (`active`), so it's a full listing: a job that's no longer
active closes like a company board's. Quirks:
- No description: only title, company, locations, the employer's URL, dates, terms ("Summer
  2027"), category, degrees and sponsorship. `normalize()` writes those few facts as the
  description, so scoring's degree and sponsorship checks can read them. Rank 3: any other
  source's copy of the job owns its details (app/sources/base.py, LINK_RANK).
- `url` is the employer's own posting. Rows on a company board we already fetch are skipped
  (app/sources/board_urls.py): the board has the same job in full.
- Short city names: "SF", "NYC", "LA" (expanded, so the location filter's "San Francisco"
  matches); remote jobs say "Remote in USA".
- `is_visible: false` rows are hidden in the README; they're skipped too.
- `date_posted` is Unix seconds.
"""

import logging
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ValidationInfo, field_validator

from app.config import SimplifyList
from app.sources.base import Listing, RawJob, SearchQuery, SourceError, SourceSkipped, payload_id
from app.sources.board_urls import board_ref
from app.sources.http import PoliteHttp
from app.sources.job_type import classify_job_type
from app.sources.text import join_locations, mentions_remote

log = logging.getLogger(__name__)

RAW_URL = "https://raw.githubusercontent.com/{repo}/{branch}/.github/scripts/listings.json"
# Simplify's short names for big cities, as the boards write them.
CITY_NAMES = {
    "SF": "San Francisco, CA",
    "South SF": "South San Francisco, CA",
    "NYC": "New York, NY",
    "LA": "Los Angeles, CA",
}
NOT_GIVEN = {"", "N/A", "Other"}  # placeholder values for terms and sponsorship


class _SimplifyJob(BaseModel):
    id: str
    title: str
    company_name: str
    url: str
    locations: list[str] = []
    date_posted: int | None = None
    category: str = ""
    terms: list[str] = []
    degrees: list[str] = []
    sponsorship: str = ""

    @field_validator("locations", "category", "terms", "degrees", "sponsorship", mode="before")
    @classmethod
    def _null_is_empty(cls, value: Any, info: ValidationInfo) -> Any:
        # Hand-edited rows sometimes say null; that shouldn't lose the job.
        if value is None:
            return "" if info.field_name in ("category", "sponsorship") else []
        return value


class SimplifySource:
    name = "simplify"
    full_listing = True  # every job the list has ever had, with `active` saying which are open

    def __init__(
        self,
        http: PoliteHttp,
        board: str,
        listing: SimplifyList,
        *,
        enabled: bool = True,
        covered_boards: set[tuple[str, str]] | None = None,
    ) -> None:
        self.http = http
        self.board = board
        self.label = f"simplify:{board}"
        self.listing = listing
        self.enabled = enabled
        # (source, token) of the company boards we fetch; their rows are skipped.
        self.covered_boards = covered_boards or set()

    def skip_reason(self, query: SearchQuery) -> str | None:
        if not self.enabled:
            return "turned off in config.yaml (sources.simplify.enabled)"
        job_type = self.listing.job_type
        if query.job_types and job_type not in query.job_types:
            return f"a list of {job_type} jobs, and search.job_types leaves them out"
        return None

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        if reason := self.skip_reason(query):
            raise SourceSkipped(reason)
        url = RAW_URL.format(repo=self.listing.repo, branch=self.listing.branch)
        body = self.http.get_json(url)
        if not isinstance(body, list):
            raise SourceError(f"unexpected response shape from {self.label}")
        fetched_at = datetime.now(UTC)
        raws: list[RawJob] = []
        on_our_boards = 0
        for item in body:
            if not isinstance(item, dict) or item.get("active") is not True:
                continue
            if item.get("is_visible") is False:
                continue
            ref = board_ref(item["url"]) if isinstance(item.get("url"), str) else None
            if ref in self.covered_boards:
                on_our_boards += 1
                continue
            raws.append(
                RawJob(
                    source=self.name,
                    board=self.board,
                    company="",
                    payload=item,
                    fetched_at=fetched_at,
                )
            )
        log.info(
            "%s: %d open jobs, %d more skipped (on company boards we fetch)",
            self.label,
            len(raws),
            on_our_boards,
        )
        return raws

    def external_id(self, raw: RawJob) -> str:
        return payload_id(raw.payload)

    def normalize(self, raw: RawJob) -> Listing:
        job = _SimplifyJob.model_validate(raw.payload)
        title = job.title.strip()
        places = [CITY_NAMES.get(place.strip(), place) for place in job.locations]
        return Listing(
            source=self.name,
            board=self.board,
            external_id=job.id,
            url=job.url.strip(),
            title=title,
            company=job.company_name.strip(),
            location=join_locations(*places),
            remote=True if mentions_remote(*places) else None,
            employment_type=classify_job_type(title, self.listing.job_type),
            salary_min=None,
            salary_max=None,
            salary_currency=None,
            description=_facts(job, self.listing.repo),
            posted_at=datetime.fromtimestamp(job.date_posted, UTC) if job.date_posted else None,
        )


def _facts(job: _SimplifyJob, repo: str) -> str:
    """The list's few facts about the job, as its description (the list has no other text)."""
    lines = [f"Listed in {repo} on GitHub. The full description is on the employer's page."]
    if job.category.strip():
        lines.append(f"Category: {job.category.strip()}")
    terms = [term for term in job.terms if term.strip() not in NOT_GIVEN]
    if terms:
        lines.append(f"Terms: {', '.join(terms)}")
    if job.degrees:
        lines.append(f"Degrees: {', '.join(job.degrees)}")
    if job.sponsorship.strip() not in NOT_GIVEN:
        lines.append(f"Sponsorship: {job.sponsorship.strip()}")
    return "\n".join(lines)

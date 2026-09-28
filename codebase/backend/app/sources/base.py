"""The shared job types and the `JobSource` protocol every adapter implements (spec FR-3).

This is the adapter pattern: each job board speaks its own format, and each adapter translates
that format into one shared `Job`. Everything downstream (filters, dedupe, scoring, the dashboard)
only ever sees `Job`, so adding a source never changes them.

    fetch(query)   -> list[RawJob]   does the network I/O, returns the API's objects untouched
    normalize(raw) -> Job            pure translation, no I/O, so it's tested with saved fixtures
"""

import re
from typing import Any, Protocol
from urllib.parse import urlsplit

from pydantic import AwareDatetime, BaseModel, ConfigDict, field_validator

from app.sources.job_type import JobType

# Control characters (except tab and newline). Job text comes from whoever posted the job; an
# ESC byte (\x1b) in a title could rewrite lines in the terminal, so they're removed here, once,
# for every source and every later consumer.
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


class SourceError(Exception):
    """A source couldn't be fetched (network failure, bad status, unreadable response)."""


class SearchQuery(BaseModel):
    """What the user is searching for.

    Company boards have no search API, so their adapters ignore it and the runner filters locally.
    Search APIs (a later stage) send the keywords to the server.
    """

    keywords: list[str]  # a job matches if its title contains any of them


class RawJob(BaseModel):
    """One job exactly as a source returned it, plus where it came from."""

    source: str  # "greenhouse", "lever", "ashby"
    board: str  # the company's board token from config
    company: str  # display name from config
    payload: dict[str, Any]  # the API's job object, untouched
    fetched_at: AwareDatetime


class Job(BaseModel):
    """A job in the shared format every source is normalized into."""

    model_config = ConfigDict(frozen=True)

    source: str
    external_id: str  # the source's own id, always a string
    url: str  # the listing's page, where the user applies
    title: str
    company: str
    location: str | None  # all locations joined with " / "
    remote: bool | None  # None = the source doesn't say (not the same as "not remote")
    employment_type: JobType | None  # None = undecided (see app/sources/job_type.py)
    salary_min: int | None  # annual salaries only
    salary_max: int | None
    salary_currency: str | None  # e.g. "USD"; min/max mean nothing without it
    description: str  # plain text; the original HTML stays in RawJob.payload
    posted_at: AwareDatetime | None  # UTC; None when the source gives no date

    @field_validator(
        "external_id",
        "title",
        "company",
        "location",
        "salary_currency",
        "description",
    )
    @classmethod
    def _no_control_chars(cls, value: str | None) -> str | None:
        return CONTROL_CHARS.sub("", value) if value else value

    @field_validator("url")
    @classmethod
    def _web_url_only(cls, value: str) -> str:
        # The dashboard will render this as a link; "javascript:..." would run code on click.
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError(f"listing URL must be http(s), got {value[:80]!r}")
        return value


class JobSource(Protocol):
    """One job board for one company (e.g. Greenhouse for Stripe), or one search API.

    A Protocol is structural typing: any class with these attributes and methods counts as a
    JobSource, without inheriting from anything.
    """

    name: str  # the source, e.g. "greenhouse"
    label: str  # the source and board, e.g. "greenhouse:stripe"; used in logs and summaries

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        """Download jobs. Raises SourceError if the source can't be fetched."""
        ...

    def normalize(self, raw: RawJob) -> Job:
        """Translate one RawJob into a Job. Pure: no network, disk, or clock."""
        ...

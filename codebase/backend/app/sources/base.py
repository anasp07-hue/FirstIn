"""The shared job types and the `JobSource` protocol every adapter implements (spec FR-3).

This is the adapter pattern: each job board speaks its own format, and each adapter translates
that format into one shared `Listing`. Everything downstream (filters, dedupe, scoring, the
dashboard) only ever sees `Listing`, so adding a source never changes them.

    fetch(query)       -> list[RawJob]  does the network I/O, returns the API's objects untouched
    external_id(raw)   -> str           just the job's id; works even when normalize() fails
    normalize(raw)     -> Listing       pure translation, no I/O, so it's tested with saved fixtures

A `Listing` is one source's copy of a job. The database's `Job` (app/models) is the canonical
job, which merges the listings of the same real job from several sources.
"""

import re
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlsplit

from pydantic import AwareDatetime, BaseModel, ConfigDict, field_validator

from app.sources.job_type import JobType

# Control characters (except tab and newline), plus invisible Unicode formatting characters.
# Listing text comes from whoever posted the job: an ESC byte (\x1b) in a title could rewrite
# lines in the terminal, and direction overrides (U+202E) or zero-width characters can make a
# title look like something it isn't. They're removed here, once, for every source and consumer.
CONTROL_CHARS = re.compile(
    r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]"
)
# Any control or invisible character at all in a URL (including tab, newline and space) means it's
# broken or hostile. A real URL percent-encodes those.
URL_BAD_CHARS = re.compile(r"[\x00-\x20\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")

# Size limits for untrusted text, so one broken or hostile board can't fill the database.
MAX_ID_CHARS = 200
MAX_URL_CHARS = 2048
MAX_SHORT_TEXT_CHARS = 500  # title, company, location, currency
MAX_DESCRIPTION_CHARS = 50_000  # far longer than any real job description
# Salaries outside this range are nonsense (or bigger than SQLite can store), so they're dropped.
MAX_SALARY = 10_000_000


# Which source's copy of a job is trusted for its details, lowest first (ADR 0026). Company boards
# (rank 0, the default) have the full text; The Muse and the remote feeds too, but they're
# re-posts; Adzuna and Jooble send only a ~500-character snippet; SimplifyJobs' lists have no
# description at all (ADR 0029); HN posts are self-asserted (below). A job's details follow its
# best-ranked link (see app/ingest/store.py), and the dashboard links to it, so a snippet never
# replaces a full description and the user lands on the company's own page when there is one.
LINK_RANK = {
    "muse": 1,
    "remoteok": 1,
    "himalayas": 1,
    "adzuna": 2,
    "jooble": 2,
    "simplify": 3,
    "hn": 4,
}
# Sources whose company, title and location are typed by anyone: an HN post is written by
# whoever posts it. Their listings never merge with another source's job (app/ingest/store.py),
# or a poster could copy a real job's company/title/location and take over its row, its text and
# its "Open listing" link. They rank last too, for the same reason.
UNVERIFIED_SOURCES = {"hn"}


def link_rank(source: str) -> int:
    return LINK_RANK.get(source, 0)


class SourceError(Exception):
    """A source couldn't be fetched (network failure, bad status, unreadable response).

    `transient` is True when the host itself looked unwell (timeouts, refused connections, 429 or
    5xx after every retry), as opposed to a problem with this one board (404, bad JSON). The
    refresh stops asking a host after many transient failures in a row (app/ingest/fetch_pass.py).
    """

    def __init__(self, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


class SourceSkipped(Exception):  # noqa: N818 (it's an outcome, not a failure)
    """The source didn't run, on purpose: no API key, nothing configured, or no calls left today.

    Not a SourceError on purpose: adapters catch SourceError for one item's failure and carry on
    (SmartRecruiters' details do), which would swallow this and keep spending calls. The run log
    shows it as "not run", not "failed" (BoardResult.not_run_reason).
    """


class BudgetSpent(SourceSkipped):
    """The source's call budget is used up (app/sources/budget.py)."""


class FetchIncomplete(Exception):  # noqa: N818
    """A search source got some results and then had to stop (budget spent, or a later request
    failed). Only for sources that aren't full listings: their results are kept, but the search
    counts as incomplete, so the next refresh covers the same dates again (ADR 0026)."""

    def __init__(self, raws: list["RawJob"], reason: str) -> None:
        super().__init__(reason)
        self.raws = raws
        self.reason = reason


def payload_id(payload: dict[str, Any], key: str = "id") -> str:
    """The id field of a raw job, as the string normalize() would store.

    Most APIs call it `id` (an int on Greenhouse, a string elsewhere); Workable says `shortcode`.
    """
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int | str) or not str(value).strip():
        raise ValueError(f"job has no usable id: {value!r}")
    if len(str(value)) > MAX_ID_CHARS:
        raise ValueError(f"job has no usable id: longer than {MAX_ID_CHARS} characters")
    return CONTROL_CHARS.sub("", str(value))


class SearchQuery(BaseModel):
    """What the user is searching for.

    Company boards have no search API, so their adapters ignore it and the runner filters locally.
    Search APIs send the keywords to the server. The runner filters every source's results either
    way, so what a server returns never decides on its own what's kept.
    """

    keywords: list[str]  # a job matches if its title contains any of them
    # A refresh of several dashboards fetches each company board once, with every dashboard's
    # keywords in `keywords` and each dashboard's own list here (ADR 0027). Sources that fetch
    # only some jobs in full, up to a cap (SmartRecruiters), apply the cap per list. Empty = one
    # list, `keywords`.
    keyword_sets: list[list[str]] = []
    # ...unless its title has one of these (search.exclude_keywords). Sources may skip such jobs
    # early (SmartRecruiters does); the filters drop them either way.
    exclude_keywords: list[str] = []
    # Search APIs only: ask for jobs posted since then (the dashboard's since-date, FR-8b).
    # None = no date limit. Company boards ignore it: they're full listings.
    since: AwareDatetime | None = None
    # search.job_types, so search APIs can ask for them (a search for "software engineer" alone
    # returns the newest full-time jobs, which an internship search then filters out).
    job_types: list[str] = []


class RawJob(BaseModel):
    """One job exactly as a source returned it, plus where it came from."""

    source: str  # "greenhouse", "lever", "ashby", ...
    board: str  # the company's board token from config, or a search API's fixed name ("us")
    company: str  # display name from config; empty for search APIs (normalize() reads the payload)
    payload: dict[str, Any]  # the API's job object, untouched
    fetched_at: AwareDatetime
    # True = seen in the board's full listing, but not fetched in full (SmartRecruiters lists
    # summaries and needs one request per job for the rest; ADR 0025). The runner reads its id,
    # so it isn't closed, and goes no further: it's never normalized, stored or updated.
    listed_only: bool = False


class Listing(BaseModel):
    """One source's listing of a job, in the shared format every source is normalized into."""

    model_config = ConfigDict(frozen=True)

    source: str
    # The company's board token, e.g. "stripe", or a search API's fixed name; jobs close per
    # (source, board). It must never change for a given source and id.
    board: str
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

    @field_validator("external_id")
    @classmethod
    def _id_not_too_long(cls, value: str) -> str:
        # Rejected, not cut: two long ids cut to the same prefix would look like one job.
        if len(value) > MAX_ID_CHARS:
            raise ValueError(f"external_id is longer than {MAX_ID_CHARS} characters")
        return value

    @field_validator("title", "company", "location", "salary_currency")
    @classmethod
    def _cap_short_text(cls, value: str | None) -> str | None:
        return value[:MAX_SHORT_TEXT_CHARS] if value else value

    @field_validator("description")
    @classmethod
    def _cap_description(cls, value: str) -> str:
        return value[:MAX_DESCRIPTION_CHARS]

    @field_validator("salary_min", "salary_max")
    @classmethod
    def _sane_salary(cls, value: int | None) -> int | None:
        # Dropped rather than rejected, so one nonsense number doesn't lose the whole job.
        return value if value is not None and 0 <= value <= MAX_SALARY else None

    @field_validator("url")
    @classmethod
    def _web_url_only(cls, value: str) -> str:
        # The dashboard will render this as a link; "javascript:..." would run code on click.
        # Escape codes in a URL printed by the CLI could clear the screen or disguise the link.
        if len(value) > MAX_URL_CHARS or URL_BAD_CHARS.search(value):
            raise ValueError(f"listing URL is too long or has control characters: {value[:80]!r}")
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
    board: str  # the company's board token, e.g. "stripe"
    label: str  # the source and board, e.g. "greenhouse:stripe"; used in logs and summaries
    # True when fetch() returns the board's *complete* list of open jobs (company boards,
    # feeds). Only then can a job missing from a fetch be closed (spec FR-7). Search APIs
    # return a slice of results, so they're False.
    full_listing: bool

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        """Download jobs. Raises SourceError if the source can't be fetched.

        A full-listing source returns every open job or raises; it never returns a partial
        list, because any job left out would be closed.
        """
        ...

    def external_id(self, raw: RawJob) -> str:
        """Just the job's id from the raw payload. Raises if it's missing.

        Much simpler than normalize(), so a job whose other fields are broken still counts as
        "still listed" and isn't closed by mistake.
        """
        ...

    def normalize(self, raw: RawJob) -> Listing:
        """Translate one RawJob into a Listing. Pure: no network, disk, or clock."""
        ...


@runtime_checkable
class PrefilteredSource(JobSource, Protocol):
    """A full-listing source whose fetch depends on the query: it lists every job but fetches
    only some in full (SmartRecruiters fetches details for titles that match, ADR 0025).

    A cached fetch of it (app/ingest/board_cache.py) can be reused only for a query it `covers`.
    """

    def covers(self, raws: list[RawJob], query: SearchQuery) -> bool:
        """True if `raws` already have in full every job `query` would fetch in full."""
        ...


@runtime_checkable
class SkippableSource(JobSource, Protocol):
    """A full-listing source that may not run for a query: turned off in config, or a list of a
    job type that isn't searched (SimplifyJobs, HN; ADR 0029).

    The refresh asks before reading the session cache (app/ingest/board_cache.py), so a source
    turned off since its last fetch doesn't run from the cache.
    """

    def skip_reason(self, query: SearchQuery) -> str | None:
        """Why it won't run for `query` (fetch() raises SourceSkipped with it), or None."""
        ...

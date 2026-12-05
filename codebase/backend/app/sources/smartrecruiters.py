"""SmartRecruiters job boards: https://developers.smartrecruiters.com/docs/posting-api

Two public endpoints, no key needed:
- GET api.smartrecruiters.com/v1/companies/{company}/postings?limit=100&offset=N returns one page
  of short summaries (id, title, location, date, type) and `totalFound`. No description or link.
- GET .../postings/{id} returns one posting in full: description sections and `postingUrl`.

A big company lists hundreds of postings, and fetching each in full at 1 request/s would take
minutes per refresh. So fetch() works in two phases (ADR 0025):
1. Page through the summaries, newest first, and stop at the first page that reaches postings
   older than `search.max_age_days` (ADR 0033): the filters drop those anyway, and many boards
   are staffing agencies' abandoned listings from years ago (one request instead of up to 17).
   The ids read are the full listing *of that window*, so a posting removed within it closes as
   before, and one that ages past it closes then: older summaries are dropped even from the last
   page read, so where the paging stopped never decides. Without `max_age_days`, every page.
2. Fetch in full only the postings whose title passes the search's keyword and exclude-word
   checks (the filters' own functions, so nothing they'd keep is lost), newest first, at most
   `max_details` of them. A refresh of several dashboards fetches the board once
   (`SearchQuery.keyword_sets`, ADR 0027), and the cap applies per dashboard, so one dashboard's
   titles never use up another's. The rest come back `listed_only`: the runner reads their id and
   stores nothing.
A detail request that fails leaves just the summary, which normalize() can't read, so that job
is counted as skipped (and stays open). Closing needs only the summaries, so the board doesn't fail.

Quirks:
- `fullLocation` keeps blank parts ("Sydney, , Australia"); `location.remote` is an explicit flag.
- `typeOfEmployment.label` is "Full-time", "Part-time", "Intern", "Contract", ...
- Description sections can lack `text`. `companyDescription` (the same blurb on every job) is
  left out: it would add the company's own words to every job's skills and embedding.
- No salary fields. An unknown company id isn't an error: 200 with no postings.
- Paging by offset can skip or repeat a posting added or removed mid-way, so the fetch fails
  rather than close a job by mistake: a full read's distinct ids must add up to `totalFound`, and
  a read stopped early must see no id twice and the same `totalFound` on every page.
- Summaries come newest first by `releasedDate` (checked live 2026-12-05). If a read finds them
  out of order, it doesn't stop early (every page is read). An undated or unreadable date counts
  as new, so it never stops the paging.
"""

import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import AwareDatetime, BaseModel, ValidationError

from app.sources.base import Listing, RawJob, SearchQuery, SourceError, payload_id
from app.sources.http import PoliteHttp
from app.sources.job_type import classify_job_type
from app.sources.text import excluded_word, has_keyword, html_to_text, mentions_remote

log = logging.getLogger(__name__)

API_URL = "https://api.smartrecruiters.com/v1/companies/{company}/postings"
PAGE_SIZE = 100  # the most the API returns per page
MAX_POSTINGS = 10_000  # far more than any real board; stops a misbehaving API from looping
DEFAULT_MAX_DETAILS = 100  # postings fetched in full per board and refresh; config can change it
SECTIONS = ("jobDescription", "qualifications", "additionalInformation")
# A posting id goes into the detail URL's path, so it must be a plain id, not "../x".
PLAIN_ID = re.compile(r"[A-Za-z0-9_-]+")


class _Page(BaseModel):
    totalFound: int
    content: list[dict]


class _Location(BaseModel):
    fullLocation: str | None = None
    remote: bool = False


class _Label(BaseModel):
    label: str | None = None


class _Section(BaseModel):
    title: str = ""
    text: str = ""


class _JobAd(BaseModel):
    sections: dict[str, _Section] = {}


class _Posting(BaseModel):
    """A posting in full (the detail endpoint). A bare summary fails here: it has no jobAd."""

    id: str
    name: str
    postingUrl: str
    releasedDate: AwareDatetime | None = None
    location: _Location = _Location()
    typeOfEmployment: _Label | None = None
    jobAd: _JobAd


class SmartRecruitersSource:
    name = "smartrecruiters"
    full_listing = True  # phase 1's ids are the complete listing (within `max_age_days`)

    def __init__(
        self,
        http: PoliteHttp,
        board: str,
        company: str,
        max_details: int = DEFAULT_MAX_DETAILS,
        max_age_days: int | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.http = http
        self.board = board
        self.company = company
        self.max_details = max_details
        self.max_age_days = max_age_days
        self.clock = clock
        self.label = f"{self.name}:{board}"

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        fetched_at = self.clock()
        cutoff = fetched_at - timedelta(days=self.max_age_days) if self.max_age_days else None
        summaries = self._summaries(cutoff)
        chosen = self._chosen(summaries, query)
        details = self._details(chosen)
        tried = {_summary_id(summary) for summary in chosen}

        raws = []
        for summary in summaries:
            posting_id = _summary_id(summary)
            payload = details.get(posting_id, summary) if posting_id else summary
            raws.append(
                RawJob(
                    source=self.name,
                    board=self.board,
                    company=self.company,
                    payload=payload,
                    fetched_at=fetched_at,
                    # A failed detail isn't listed-only: it's a job we wanted but couldn't read.
                    listed_only=posting_id not in tried,
                )
            )
        return raws

    def _summaries(self, cutoff: datetime | None) -> list[dict[str, Any]]:
        """Every summary, or with `cutoff`, the ones released since then (newest first)."""
        url = API_URL.format(company=self.board)
        summaries: list[dict[str, Any]] = []
        totals: set[int] = set()
        stopped_early = False
        newest_first = True  # stays True while every dated summary read is no newer than the last
        oldest = datetime.max.replace(tzinfo=UTC)
        while True:
            body = self.http.get_json(
                url, params={"limit": str(PAGE_SIZE), "offset": str(len(summaries))}
            )
            try:
                page = _Page.model_validate(body)
            except ValidationError as error:
                raise SourceError(f"unexpected response shape from {self.label}") from error
            if page.totalFound > MAX_POSTINGS:
                raise SourceError(f"{self.label} lists {page.totalFound:,} postings, too many")
            totals.add(page.totalFound)
            summaries += page.content
            for summary in page.content:
                released = _released(summary)
                if released != UNDATED:
                    newest_first = newest_first and released <= oldest
                    oldest = min(oldest, released)
            if not page.content or len(summaries) >= page.totalFound:
                break
            if cutoff and newest_first and _released(page.content[-1]) < cutoff:
                stopped_early = True
                break

        ids = [_summary_id(summary) for summary in summaries]
        distinct = len({posting_id for posting_id in ids if posting_id}) + ids.count(None)
        if stopped_early and (distinct != len(ids) or len(totals) > 1):
            raise SourceError(
                f"{self.label}'s listing changed while it was read; the next refresh will try again"
            )
        if not stopped_early and distinct != page.totalFound:
            raise SourceError(
                f"{self.label}'s listing changed while it was read ({distinct} distinct "
                f"postings, {page.totalFound} expected); the next refresh will try again"
            )
        if not summaries:
            log.warning("%s has no postings; is the company id right?", self.label)
        if cutoff and not newest_first:
            log.warning("%s: postings aren't newest first; read every page", self.label)
        if cutoff:
            summaries = [summary for summary in summaries if _released(summary) >= cutoff]
        return summaries

    def _details(self, summaries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """posting id -> the posting in full, for each detail request that worked."""
        details: dict[str, dict[str, Any]] = {}
        for summary in summaries:
            posting_id = _summary_id(summary)
            assert posting_id is not None  # _worth_fetching() checked it
            try:
                detail = self.http.get_json(f"{API_URL.format(company=self.board)}/{posting_id}")
            except SourceError as error:
                log.warning("%s: couldn't fetch posting %s: %s", self.label, posting_id, error)
                continue
            if not isinstance(detail, dict) or _summary_id(detail) != posting_id:
                log.warning("%s: posting %s came back as something else", self.label, posting_id)
                continue
            details[posting_id] = detail
        return details

    def _chosen(
        self, postings: list[dict[str, Any]], query: SearchQuery, quiet: bool = False
    ) -> list[dict[str, Any]]:
        """The postings to fetch in full: for each dashboard's keywords (or just the query's),
        the newest `max_details` whose titles match. `quiet` skips the log lines (for `covers`,
        which only checks a fetch already made)."""
        chosen: dict[str, dict[str, Any]] = {}
        for keywords in query.keyword_sets or [query.keywords]:
            wanted = [
                posting
                for posting in postings
                if self._worth_fetching(posting, keywords, query.exclude_keywords, quiet)
            ]
            # Newest first, so the cap leaves out the oldest. ISO dates sort as text.
            wanted.sort(key=lambda posting: str(posting.get("releasedDate") or ""), reverse=True)
            if len(wanted) > self.max_details and not quiet:
                log.warning(
                    "%s: %d titles match; fetching the first %d in full, the rest by id only",
                    self.label,
                    len(wanted),
                    self.max_details,
                )
            for posting in wanted[: self.max_details]:
                chosen.setdefault(str(_summary_id(posting)), posting)
        return list(chosen.values())

    def _worth_fetching(
        self, summary: dict[str, Any], keywords: list[str], exclude: list[str], quiet: bool
    ) -> bool:
        """True if the title passes the search's title checks and the id is safe in a URL."""
        title, posting_id = summary.get("name"), _summary_id(summary)
        if not isinstance(title, str) or posting_id is None:
            return False  # unreadable: the runner counts it and closing waits
        if not has_keyword(title, keywords) or excluded_word(title, exclude):
            return False
        if not PLAIN_ID.fullmatch(posting_id):
            if not quiet:
                log.warning(
                    "%s: posting id %r isn't a plain id; not fetched", self.label, posting_id
                )
            return False
        return True

    def covers(self, raws: list[RawJob], query: SearchQuery) -> bool:
        """True if every job this query would fetch in full (same keywords, same cap) was fetched
        in full. A job whose detail request failed isn't listed-only, so it doesn't force a
        refetch; the next fetch after the cache expires tries it again."""
        wanted = {
            _summary_id(posting)
            for posting in self._chosen([r.payload for r in raws], query, quiet=True)
        }
        return not any(raw.listed_only and _summary_id(raw.payload) in wanted for raw in raws)

    def external_id(self, raw: RawJob) -> str:
        return payload_id(raw.payload)

    def normalize(self, raw: RawJob) -> Listing:
        posting = _Posting.model_validate(raw.payload)
        location = _clean_location(posting.location.fullLocation)
        job_type = posting.typeOfEmployment.label if posting.typeOfEmployment else None
        return Listing(
            source=self.name,
            board=raw.board,
            external_id=posting.id,
            url=posting.postingUrl,
            title=posting.name.strip(),
            company=raw.company,
            location=location,
            remote=posting.location.remote or mentions_remote(location),
            employment_type=classify_job_type(posting.name, job_type),
            salary_min=None,
            salary_max=None,
            salary_currency=None,
            description=_description(posting),
            posted_at=posting.releasedDate.astimezone(UTC) if posting.releasedDate else None,
        )


UNDATED = datetime.max.replace(tzinfo=UTC)


def _released(summary: dict[str, Any]) -> datetime:
    """When the posting was released; an undated or unreadable one counts as just now, so it's
    kept and never stops the paging."""
    try:
        released = datetime.fromisoformat(str(summary["releasedDate"]))
    except (KeyError, ValueError):
        return UNDATED
    return released if released.tzinfo else released.replace(tzinfo=UTC)


def _summary_id(summary: dict[str, Any]) -> str | None:
    try:
        return payload_id(summary)
    except ValueError:
        return None


def _clean_location(full_location: str | None) -> str | None:
    """Without the blank parts: "Sydney, , Australia" becomes "Sydney, Australia"."""
    parts = (part.strip() for part in (full_location or "").split(","))
    return ", ".join(part for part in parts if part) or None


def _description(posting: _Posting) -> str:
    parts: list[str] = []
    for key in SECTIONS:
        section = posting.jobAd.sections.get(key)
        text = html_to_text(section.text) if section else ""
        if section and text:
            parts += [section.title.strip(), text]
    return "\n\n".join(part for part in parts if part)

"""Hacker News "Who is hiring?": the monthly thread, through Algolia's HN API (Stage 9d, ADR 0029).

Two requests, no key: hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring finds
the newest thread by the `whoishiring` account, and /api/v1/items/<id> returns it with every
comment. Each top-level comment is one company's post; replies are questions, not jobs.

The thread is a full listing for its month: a post that's deleted, or last month's posts once a
new thread is out, close like a company board's jobs. The HN post's own page is the job's link,
since many posts only give an email address.

Posts are free text, so the parser is tolerant: it reads the first line in the thread's convention,
`Company | Role | Location | REMOTE | Full-time | URL` (the company first, the other fields in any
order), and a post it can't read raises in `normalize()`, which the runner logs and counts as
skipped (app/ingest/run.py), so one odd post never stops the rest. About a third of posts are
skipped: their first line names no role ("Multiple roles"), or they're prose. A post naming several
roles is one job whose title is the role fields as written ("Software Engineers, SRE"), because the
keyword filter matches any title containing a keyword (or its plural).
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import BaseModel

from app.config import HackerNewsConfig
from app.sources.base import Listing, RawJob, SearchQuery, SourceError, SourceSkipped, payload_id
from app.sources.http import PoliteHttp
from app.sources.job_type import classify_job_type
from app.sources.text import REMOTE_WORD, html_to_text

SEARCH_URL = "https://hn.algolia.com/api/v1/search_by_date"
ITEM_URL = "https://hn.algolia.com/api/v1/items/{id}"
POST_URL = "https://news.ycombinator.com/item?id={id}"
# Not "Who wants to be hired?" or "Freelancer? Seeking freelancer?", posted at the same time.
THREAD_TITLE = re.compile(r"^Ask HN: Who is hiring\?", re.IGNORECASE)

# What each first-line field is: a URL, else a role (every one joins the title), else a job type,
# a note (salary, visa, hours), a workplace ("REMOTE"); anything else is a place.
# A link, or a field that's only a domain ("acme.io/jobs"); not ".NET Developer".
URL_FIELD = re.compile(
    r"https?://|www\.|^[\w.-]+\.(?:com|io|ai|org|net|co|dev|app)(?:/\S*)?$", re.IGNORECASE
)
SALARY_FIELD = re.compile(r"[$€£]\s?\d|\b\d+\s?k\b|\bequity\b|\bsalary\b", re.IGNORECASE)
VISA_FIELD = re.compile(r"\bvisa\b|\bsponsor", re.IGNORECASE)
TYPE_FIELD = re.compile(
    r"\b(?:full|part)[- ]?time\b|\bcontract(?:or)?\b|\bfreelance\b|\bpermanent\b", re.IGNORECASE
)
ROLE_WORDS = re.compile(
    r"\b(?:engineers?|engineering|developers?|scientists?|designers?|managers?|interns?|"
    r"internships?|architects?|researchers?|analysts?|leads?|director|head of|sres?|devops|"
    r"consultants?|specialists?|administrators?|programmers?|technicians?|recruiters?|writers?|"
    r"marketers?|founding|cto|vp|accountants?|associates?|representatives?|coordinators?|"
    r"executives?|officers?|swes?|sdes?|technical staff)\b",
    re.IGNORECASE,
)
INTERN_WORDS = {"intern", "interns", "internship", "internships"}
# Fields that aren't a place even without a salary in them ("REMOTE (any timezone)" is a
# workplace, so it can still stand in for the location).
NOT_A_PLACE = re.compile(
    r"\bhours?\b|\bhourly\b|\btime ?zones?\b|\b(?:GMT|UTC|CET|EST|PST)\b|\bcitizens?(?:hip)?\b|"
    r"\bclearance\b|\byoe\b",
    re.IGNORECASE,
)
ON_SITE = re.compile(r"\b(?:on-?site|in-?person|in office|hybrid)\b", re.IGNORECASE)
NO_REMOTE = re.compile(r"\bno remote\b|\bnot remote\b", re.IGNORECASE)
# A field that says only where you work, not where: "REMOTE", "HYBRID (2 days/week)", "100%
# Remote (Global)". Parentheses are removed first, then these words, digits and punctuation.
WORKPLACE_WORDS = re.compile(
    r"\b(?:remote|on-?site|in-?person|in office|hybrid|only|fully|or|and|ok|first)\b",
    re.IGNORECASE,
)
PARENTHESES = re.compile(r"\([^()]*\)")
TRAILING_PARENTHESES = re.compile(r"\s*\([^()]*\)\s*$")  # "MixRank (YC S11)" -> "MixRank"


class _Comment(BaseModel):
    id: int
    created_at_i: int
    text: str | None = None
    author: str | None = None


@dataclass(frozen=True)
class Header:
    """What a post's first line says."""

    company: str
    title: str
    location: str | None
    remote: bool | None
    job_type_text: str  # the fields that say full-time, contract, ...


class HackerNewsSource:
    name = "hn"
    board = "whoishiring"
    label = "hn:whoishiring"
    full_listing = True  # the newest thread's posts; last month's close when a new one is out

    def __init__(self, http: PoliteHttp, config: HackerNewsConfig) -> None:
        self.http = http
        self.config = config

    def skip_reason(self, query: SearchQuery) -> str | None:
        return None if self.config.enabled else "turned off in config.yaml (sources.hn.enabled)"

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        if reason := self.skip_reason(query):
            raise SourceSkipped(reason)
        thread_id = self._newest_thread()
        thread = self.http.get_json(ITEM_URL.format(id=thread_id))
        if not isinstance(thread, dict) or not isinstance(thread.get("children"), list):
            raise SourceError(f"unexpected response shape from {self.label} (thread {thread_id})")
        fetched_at = datetime.now(UTC)
        return [
            RawJob(
                source=self.name,
                board=self.board,
                company="",
                # Without its replies, which aren't jobs and would fill the session cache.
                payload={key: value for key, value in post.items() if key != "children"},
                fetched_at=fetched_at,
            )
            for post in thread["children"]
            # A deleted post has no text and no author; it's gone, so it's left out (and closes).
            if isinstance(post, dict) and post.get("text") and post.get("author")
        ]

    def _newest_thread(self) -> int:
        found = self.http.get_json(
            SEARCH_URL, params={"tags": "story,author_whoishiring", "hitsPerPage": "10"}
        )
        hits = found.get("hits") if isinstance(found, dict) else None
        if not isinstance(hits, list):
            raise SourceError(f"unexpected response shape from {self.label} (search)")
        for hit in hits:  # newest first
            if not isinstance(hit, dict) or not isinstance(hit.get("title"), str):
                continue
            if THREAD_TITLE.match(hit["title"]) and str(hit.get("objectID", "")).isdigit():
                return int(hit["objectID"])
        raise SourceError(f'{self.label}: no "Ask HN: Who is hiring?" thread in the newest stories')

    def external_id(self, raw: RawJob) -> str:
        return payload_id(raw.payload)

    def normalize(self, raw: RawJob) -> Listing:
        post = _Comment.model_validate(raw.payload)
        description = html_to_text(post.text)
        header = parse_header(description.split("\n", 1)[0])
        return Listing(
            source=self.name,
            board=self.board,
            external_id=str(post.id),
            url=POST_URL.format(id=post.id),
            title=header.title,
            company=header.company,
            location=header.location,
            remote=header.remote,
            employment_type=classify_job_type(header.title, header.job_type_text),
            salary_min=None,
            salary_max=None,
            salary_currency=None,
            description=description,
            posted_at=datetime.fromtimestamp(post.created_at_i, UTC),
        )


def parse_header(line: str) -> Header:
    """Read `Company | Role | Location | REMOTE | ...`. Raises ValueError when the line doesn't
    follow it (no "|", or no field that names a role), so the post is skipped and logged."""
    fields = [field.strip() for field in line.split("|") if field.strip()]
    if len(fields) < 2:
        raise ValueError(f"first line isn't 'Company | Role | ...': {line[:80]!r}")
    company = TRAILING_PARENTHESES.sub("", fields[0]).strip() or fields[0]
    roles: list[str] = []
    places: list[str] = []
    workplaces: list[str] = []
    types: list[str] = []
    notes: list[str] = []  # salary, visa, hours, time zones: they may still say "remote"
    for field in fields[1:]:
        if URL_FIELD.search(field):
            continue
        # Roles first: "Java Developer (Full-Time)" and "Junior SWE ($300k)" are the role.
        # Every field naming one joins the title ("AI Product Engineer | AI Product Manager").
        # A later "Summer internship (May-August)" says the job type, not another role.
        words = {word.lower() for word in ROLE_WORDS.findall(field)}
        if words and not (roles and words <= INTERN_WORDS):
            roles.append(field)
            if TYPE_FIELD.search(field):
                types.append(field)
        elif words or TYPE_FIELD.search(field):
            types.append(field)
        elif SALARY_FIELD.search(field) or VISA_FIELD.search(field):
            notes.append(field)
        elif NOT_A_PLACE.search(field) and not REMOTE_WORD.search(field):
            notes.append(field)
        elif _only_workplace(field):
            workplaces.append(field)
        else:
            places.append(field)
    if not roles:
        raise ValueError(f"no role in the first line: {line[:80]!r}")
    remote_fields = [field for field in places + workplaces if REMOTE_WORD.search(field)]
    location = places[0] if places else (remote_fields[0] if remote_fields else None)
    return Header(
        company=company,
        title=", ".join(roles),
        location=location,
        remote=_remote(places + workplaces + notes + types),
        job_type_text=" ".join(types),
    )


def _only_workplace(field: str) -> bool:
    """True for "REMOTE", "ONSITE (5 days/week)" or "100% Remote (Global)": no place in it."""
    rest = WORKPLACE_WORDS.sub(" ", PARENTHESES.sub(" ", field))
    return not re.sub(r"[\W\d_]+", "", rest)


def _remote(fields: list[str]) -> bool | None:
    """True if a field says remote ("ONSITE or REMOTE (US)" too), False if it says on-site or
    hybrid only, None if the post doesn't say."""
    if any(NO_REMOTE.search(field) for field in fields):
        return False
    if any(REMOTE_WORD.search(field) for field in fields):
        return True
    if any(ON_SITE.search(field) for field in fields):
        return False
    return None

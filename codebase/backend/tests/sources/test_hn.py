"""Hacker News "Who is hiring?": the monthly thread, parsed tolerantly (Stage 9d, ADR 0029)."""

import copy
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine

from app.config import HackerNewsConfig, SearchDefaults
from app.ingest.run import process_board
from app.sources.base import Listing, SearchQuery, SourceSkipped
from app.sources.hn import HackerNewsSource, parse_header
from app.sources.http import PoliteHttp, make_client
from tests.sources.helpers import load_fixture

FIXTURE = load_fixture("hn.json")
THREAD = FIXTURE["item"]["id"]  # "Ask HN: Who is hiring? (November 2026)"
NOW = datetime(2026, 11, 5, tzinfo=UTC)
ANYTHING = SearchDefaults(max_age_days=None)
ALL = SearchQuery(keywords=[])


def hn(
    search: Any = None, item: Any = None, *, enabled: bool = True, status: int = 200
) -> tuple[HackerNewsSource, list[httpx.Request]]:
    """The source with a fake Algolia API: the search and the thread from the fixture."""
    seen: list[httpx.Request] = []
    search = FIXTURE["search"] if search is None else search
    item = FIXTURE["item"] if item is None else item

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if status != 200:
            return httpx.Response(status)
        if request.url.path == "/api/v1/search_by_date":
            return httpx.Response(200, json=search)
        if request.url.path == f"/api/v1/items/{THREAD}":
            return httpx.Response(200, json=item)
        return httpx.Response(404)

    http = PoliteHttp(make_client(httpx.MockTransport(handler)), sleep=lambda _: None)
    return HackerNewsSource(http, HackerNewsConfig(enabled=enabled)), seen


def by_company() -> dict[str, Listing]:
    source, _ = hn()
    result = process_board(source, ALL, ANYTHING, NOW)
    return {job.company: job for job in result.listings}


def test_it_reads_the_newest_who_is_hiring_thread_not_who_wants_to_be_hired() -> None:
    source, seen = hn()
    raws = source.fetch(ALL)
    # The fixture's search lists "Who wants to be hired?" first, as Algolia may (same time).
    assert FIXTURE["search"]["hits"][0]["title"].startswith("Ask HN: Who wants to be hired?")
    assert [request.url.path for request in seen] == [
        "/api/v1/search_by_date",
        f"/api/v1/items/{THREAD}",
    ]
    assert seen[0].url.params["tags"] == "story,author_whoishiring"
    assert len(raws) == 10  # the deleted post is left out


def test_replies_are_not_jobs() -> None:
    source, _ = hn()
    ids = {raw.payload["id"] for raw in source.fetch(ALL)}
    reply = FIXTURE["item"]["children"][0]["children"][0]["id"]
    assert reply not in ids


def test_fields_are_mapped() -> None:
    job = by_company()["Simple Analytics"]
    assert job.title == "DevOps Engineer"
    assert job.location == "REMOTE (worldwide, any timezone)"
    assert job.remote is True
    assert job.employment_type == "full-time"
    assert job.url == "https://news.ycombinator.com/item?id=50338732"
    assert job.posted_at == datetime.fromtimestamp(
        FIXTURE["item"]["children"][0]["created_at_i"], UTC
    )
    assert job.description.startswith("Simple Analytics | DevOps Engineer")
    assert "<" not in job.description and "&#x2F;" not in job.description
    assert (job.source, job.board, job.external_id) == ("hn", "whoishiring", "50338732")


def test_posts_whose_first_line_it_cant_read_are_skipped_and_counted() -> None:
    source, _ = hn()
    result = process_board(source, ALL, ANYTHING, NOW)
    assert result.ok
    # Shepherd names no role; Duranta's first line is prose.
    assert result.skipped == 2
    assert "Shepherd" not in by_company() and len(result.listings) == 8


def test_an_intern_post() -> None:
    job = by_company()["CNH"]
    assert (job.title, job.location, job.remote) == ("AI Engineer Intern", "Tempe, AZ, USA", False)
    assert job.employment_type == "internship"


def test_the_company_loses_its_parenthesis() -> None:
    jobs = by_company()
    assert jobs["MixRank"].title == "Software Engineers"
    assert jobs["MixRank"].remote is True
    # Several role fields make one title.
    distru = "AI Product Engineer, AI Product Manager, VP of Product (AI focus)"
    assert jobs["Distru"].title == distru


def test_keywords_are_matched_locally() -> None:
    source, _ = hn()
    result = process_board(source, SearchQuery(keywords=["software engineer"]), ANYTHING, NOW)
    assert [job.company for job in result.matched] == ["MixRank"]


@pytest.mark.parametrize(
    ("line", "company", "title", "location", "remote"),
    [
        (
            "Synteq | Growth Lead & Systems Administrator | Austin, TX | REMOTE (US) | Full-time",
            "Synteq", "Growth Lead & Systems Administrator", "Austin, TX", True,
        ),
        (
            "Uncountable | NY, SF, London (UK) & Toronto (CA) (In-Person) | Full-Stack Engineering",
            "Uncountable", "Full-Stack Engineering",
            "NY, SF, London (UK) & Toronto (CA) (In-Person)", False,
        ),
        (
            "Acme | Backend Developer | HYBRID (2 days/week in office) | Berlin",
            "Acme", "Backend Developer", "Berlin", False,
        ),
        ("Acme | Data Scientist | REMOTE (US only)", "Acme", "Data Scientist", "REMOTE (US only)", True),  # noqa: E501
        ("Acme | Designer | NYC | NO REMOTE", "Acme", "Designer", "NYC", False),
        ("Acme | Founding Engineer | Paris", "Acme", "Founding Engineer", "Paris", None),
        (
            "Acme | Java Developer (Full-Time) | Junior SWE ($120k) | NYC | 9am-5pm EST hours",
            "Acme", "Java Developer (Full-Time), Junior SWE ($120k)", "NYC", None,
        ),
        (
            "Acme | Agent Engineer | REMOTE (anywhere, EST hours) | Full-time",
            "Acme", "Agent Engineer", "REMOTE (anywhere, EST hours)", True,
        ),
        (
            "Acme (https://acme.example) | ML Researcher | $150k-$200k | Visa sponsorship | London",
            "Acme", "ML Researcher", "London", None,
        ),
    ],
)  # fmt: skip
def test_parse_header(
    line: str, company: str, title: str, location: str, remote: bool | None
) -> None:
    header = parse_header(line)
    assert (header.company, header.title, header.location, header.remote) == (
        company,
        title,
        location,
        remote,
    )


@pytest.mark.parametrize(
    "line",
    [
        "We are hiring engineers in Berlin!",  # no fields
        "Shepherd (Series B) | ONSITE | San Francisco, CA",  # no role
        "Apply here: https://example.com",
        "",
    ],
)
def test_lines_that_dont_follow_the_convention_raise(line: str) -> None:
    with pytest.raises(ValueError):
        parse_header(line)


def test_contract_and_part_time_fields_decide_the_job_type() -> None:
    assert parse_header("Acme | Prototype Developer | REMOTE | Contract, part-time").job_type_text
    source, _ = hn()
    raw = source.fetch(ALL)[0]
    raw.payload["text"] = "Acme | Prototype Developer | REMOTE | Contract<p>More."
    assert source.normalize(raw).employment_type == "contract"


def test_turned_off_is_not_run() -> None:
    source, seen = hn(enabled=False)
    with pytest.raises(SourceSkipped, match="sources.hn.enabled"):
        source.fetch(ALL)
    assert seen == []


def test_no_thread_in_the_search_is_an_error() -> None:
    search = copy.deepcopy(FIXTURE["search"])
    search["hits"] = [hit for hit in search["hits"] if "Who is hiring" not in hit["title"]]
    source, _ = hn(search)
    result = process_board(source, ALL, ANYTHING, NOW)
    assert result.error and 'no "Ask HN: Who is hiring?" thread' in result.error


@pytest.mark.parametrize(
    ("search", "item"),
    [({"results": []}, None), (None, {"id": THREAD, "children": "nope"})],
)
def test_an_unexpected_shape_is_an_error(search: Any, item: Any) -> None:
    source, _ = hn(search, item)
    result = process_board(source, ALL, ANYTHING, NOW)
    assert result.error and "unexpected response shape from hn:whoishiring" in result.error


def test_a_failed_fetch_is_recorded_not_raised() -> None:
    source, _ = hn(status=503)
    result = process_board(source, ALL, ANYTHING, NOW)
    assert result.error and "503" in result.error


def test_a_deleted_post_closes(engine: Engine) -> None:
    from app.ingest.refresh import refresh_dashboard
    from tests.ingest.test_refresh import jobs, make_dashboard

    dashboard = make_dashboard(engine, "Eng", "engineer")
    first = refresh_dashboard(engine, dashboard, [hn()[0]], [], ANYTHING, clock=lambda: NOW)
    stored = first.boards[0].counts.new
    assert stored >= 5
    item = copy.deepcopy(FIXTURE["item"])
    item["children"][0] |= {"text": None, "author": None}  # Simple Analytics deleted its post
    later = NOW + timedelta(days=1)
    second = refresh_dashboard(
        engine, dashboard, [hn(item=item)[0]], [], ANYTHING, clock=lambda: later
    )
    assert second.boards[0].counts.closed == 1
    closed = [job.company for job in jobs(engine) if job.closed_at is not None]
    assert closed == ["Simple Analytics"]


def test_replies_are_not_kept_in_the_payload() -> None:
    source, _ = hn()
    assert all("children" not in raw.payload for raw in source.fetch(ALL))


@pytest.mark.parametrize(
    ("line", "title"),
    [
        ("Acme | Senior .NET Engineer | NYC", "Senior .NET Engineer"),
        ("Acme | ASP.NET Developer | NYC", "ASP.NET Developer"),
        ("Acme | Engineers (apply at acme.io/jobs) | NYC", "Engineers (apply at acme.io/jobs)"),
    ],
)
def test_a_dot_net_role_is_not_a_url(line: str, title: str) -> None:
    assert parse_header(line).title == title


def test_a_domain_field_is_a_url_not_a_place() -> None:
    assert parse_header("Acme | Engineer | acme.io/careers | Berlin").location == "Berlin"

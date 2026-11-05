"""The runner: failures in one board or one job never stop the rest."""

from datetime import UTC, datetime
from typing import Any

import httpx

from app.config import CompanyBoards, SearchDefaults, SourcesConfig
from app.ingest.run import build_sources, collect, fetch_raws, filter_board, read_board
from app.sources.base import Listing, RawJob, SearchQuery
from app.sources.http import PoliteHttp, make_client
from app.sources.smartrecruiters import SmartRecruitersSource
from tests.sources.helpers import load_fixture

NOW = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)
ANYTHING = SearchDefaults(max_age_days=None)  # no filters except the keyword
GREENHOUSE = load_fixture("greenhouse.json")


def boards_only(sources: list[Any]) -> list[Any]:
    """Company boards only: without the search APIs, feeds and lists (always built; tested with
    their adapters and in test_search_sources.py)."""
    lists = {"simplify", "hn"}
    return [source for source in sources if source.full_listing and source.name not in lists]


def routed_http(routes: dict[str, httpx.Response]) -> PoliteHttp:
    """Answers each URL path from `routes`; anything else is a 404."""

    def handler(request: httpx.Request) -> httpx.Response:
        return routes.get(request.url.path, httpx.Response(404))

    return PoliteHttp(make_client(httpx.MockTransport(handler)), sleep=lambda _: None)


def test_build_sources_makes_one_adapter_per_company() -> None:
    companies = CompanyBoards(
        greenhouse={"stripe": "Stripe"},
        lever={"zoox": "Zoox"},
        ashby={"ramp": "Ramp"},
        smartrecruiters={"Wix2": "Wix"},
        workable={"huggingface": "Hugging Face"},
    )
    labels = [source.label for source in build_sources(companies, routed_http({}))]
    assert labels == [
        "greenhouse:stripe",
        "lever:zoox",
        "ashby:ramp",
        "smartrecruiters:Wix2",
        "workable:huggingface",
        "adzuna:us",
        "jooble:all",
        "muse:all",
        "himalayas:all",
        "remoteok:all",
        "simplify:internships",
        "simplify:new-grad",
        "hn:whoishiring",
    ]
    boards = [source.label for source in boards_only(build_sources(companies, routed_http({})))]
    assert boards == labels[:5]


def test_the_detail_cap_reaches_smartrecruiters() -> None:
    companies = CompanyBoards(smartrecruiters={"Wix2": "Wix"})
    settings = SourcesConfig(smartrecruiters_max_details=7)
    (source,) = boards_only(build_sources(companies, routed_http({}), settings))
    assert isinstance(source, SmartRecruitersSource) and source.max_details == 7


def test_one_failing_board_does_not_stop_the_others() -> None:
    http = routed_http(
        {"/v1/boards/discord/jobs": httpx.Response(200, json=GREENHOUSE)}
    )  # "typo" gets a 404
    companies = CompanyBoards(greenhouse={"typo": "Typo Inc", "discord": "Discord"})
    report = collect(
        boards_only(build_sources(companies, http)),
        SearchQuery(keywords=["engineer"]),
        ANYTHING,
        NOW,
    )
    typo, discord = report.results
    assert typo.error is not None and "HTTP 404" in typo.error
    assert discord.error is None
    assert discord.fetched == 3
    assert discord.kept == 2  # two of the three fixture titles contain "engineer"
    assert report.boards_ok == 1
    assert {job.company for job in report.jobs} == {"Discord"}


def test_a_malformed_job_is_skipped_and_the_rest_kept() -> None:
    body = {"jobs": [*GREENHOUSE["jobs"], {"id": 99, "title": "Engineer"}]}  # no URL
    http = routed_http({"/v1/boards/discord/jobs": httpx.Response(200, json=body)})
    sources = boards_only(build_sources(CompanyBoards(greenhouse={"discord": "Discord"}), http))
    report = collect(sources, SearchQuery(keywords=["engineer"]), ANYTHING, NOW)
    (result,) = report.results
    assert (result.fetched, result.skipped, result.kept) == (4, 1, 2)
    # The broken job isn't stored, but its id still counts as "still listed" (FR-7).
    assert "99" in result.seen_ids and result.unknown_ids == 0
    assert len(result.listings) == 3  # every job that normalized, matched or not


class BuggySource:
    """An adapter with a bug: fetch raises something that isn't a SourceError."""

    name = "buggy"
    board = "acme"
    label = "buggy:acme"
    full_listing = True

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        raise ZeroDivisionError("oops")

    def external_id(self, raw: RawJob) -> str:
        raise AssertionError("never called")

    def normalize(self, raw: RawJob) -> Listing:
        raise AssertionError("never called")


class BrokenNormalizeSource:
    """An adapter whose normalize() has a bug that isn't a validation error."""

    name = "broken"
    board = "acme"
    label = "broken:acme"
    full_listing = True

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        return [RawJob(source="broken", board="acme", company="Acme", payload={}, fetched_at=NOW)]

    def external_id(self, raw: RawJob) -> str:
        return "1"

    def normalize(self, raw: RawJob) -> Listing:
        raise AttributeError("'NoneType' object has no attribute 'strip'")


def test_a_bug_in_normalize_skips_the_job_not_the_run() -> None:
    http = routed_http({"/v1/boards/d/jobs": httpx.Response(200, json=GREENHOUSE)})
    sources = [
        BrokenNormalizeSource(),
        *boards_only(build_sources(CompanyBoards(greenhouse={"d": "D"}), http)),
    ]
    report = collect(sources, SearchQuery(keywords=["engineer"]), ANYTHING, NOW)
    assert (report.results[0].fetched, report.results[0].skipped) == (1, 1)
    assert report.results[1].kept == 2


def test_a_bug_in_one_adapter_does_not_stop_the_run() -> None:
    http = routed_http({"/v1/boards/d/jobs": httpx.Response(200, json=GREENHOUSE)})
    sources = [
        BuggySource(),
        *boards_only(build_sources(CompanyBoards(greenhouse={"d": "D"}), http)),
    ]
    report = collect(sources, SearchQuery(keywords=["engineer"]), ANYTHING, NOW)
    assert report.results[0].error == "unexpected ZeroDivisionError: oops"
    assert report.results[1].kept == 2


def test_rejections_are_counted_by_reason() -> None:
    http = routed_http({"/v1/boards/d/jobs": httpx.Response(200, json=GREENHOUSE)})
    sources = boards_only(build_sources(CompanyBoards(greenhouse={"d": "D"}), http))
    report = collect(sources, SearchQuery(keywords=["engineer"]), ANYTHING, NOW)
    assert report.rejected == {"keyword not in title": 1}  # "Senior Stock Administrator"


def test_jobs_are_sorted_newest_first() -> None:
    http = routed_http({"/v1/boards/d/jobs": httpx.Response(200, json=GREENHOUSE)})
    sources = boards_only(build_sources(CompanyBoards(greenhouse={"d": "D"}), http))
    report = collect(sources, SearchQuery(keywords=["engineer"]), ANYTHING, NOW)
    dates = [job.posted_at for job in report.jobs]
    assert dates == sorted(dates, reverse=True)


def test_progress_callback_gets_every_board() -> None:
    http = routed_http({})
    sources = boards_only(build_sources(CompanyBoards(greenhouse={"a": "A", "b": "B"}), http))
    seen: list[str] = []
    collect(
        sources,
        SearchQuery(keywords=["x"]),
        ANYTHING,
        NOW,
        on_result=lambda r: seen.append(r.label),
    )
    assert seen == ["greenhouse:a", "greenhouse:b"]


# --- Stage 9a2: one fetch and read per board, one filter per dashboard ---


def discord_board() -> Any:
    http = routed_http({"/v1/boards/discord/jobs": httpx.Response(200, json=GREENHOUSE)})
    (source,) = boards_only(build_sources(CompanyBoards(greenhouse={"discord": "Discord"}), http))
    return source


def test_one_read_board_filters_differently_per_dashboard() -> None:
    source = discord_board()
    board = read_board(source, fetch_raws(source, SearchQuery(keywords=["anything"])))
    assert (board.fetched, len(board.listings), board.matched) == (3, 3, [])
    engineers = filter_board(board, ["engineer"], ANYTHING, NOW)
    stock = filter_board(board, ["stock"], ANYTHING, NOW)
    assert (engineers.kept, stock.kept) == (2, 1)
    assert stock.rejected == {"keyword not in title": 2}
    assert board.matched == [] and not board.rejected  # the read board isn't changed
    assert engineers.seen_ids == board.seen_ids == stock.seen_ids


def test_a_job_type_from_the_llm_stays_in_that_dashboards_copy() -> None:
    source = discord_board()
    board = read_board(source, fetch_raws(source, SearchQuery(keywords=["x"])))
    interns = SearchDefaults(max_age_days=None, job_types=["internship"])
    filtered = filter_board(board, ["engineer"], interns, NOW, classify=lambda _: "internship")
    assert filtered.kept == 2
    assert all(listing.employment_type is None for listing in board.listings)


def test_a_failed_fetch_reads_as_an_error_with_nothing_listed() -> None:
    http = PoliteHttp(
        make_client(httpx.MockTransport(lambda _: httpx.Response(503))), sleep=lambda _: None
    )
    (source,) = boards_only(build_sources(CompanyBoards(greenhouse={"down": "Down"}), http))
    fetched = fetch_raws(source, SearchQuery(keywords=["x"]))
    assert fetched.transient and fetched.error and "503" in fetched.error
    board = read_board(source, fetched)
    assert not board.ok and board.fetched == 0 and not board.seen_ids

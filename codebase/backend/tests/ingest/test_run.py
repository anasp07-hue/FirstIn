"""The runner: failures in one board or one job never stop the rest."""

from datetime import UTC, datetime

import httpx

from app.config import CompanyBoards, SearchDefaults
from app.ingest.run import build_sources, collect
from app.sources.base import Job, RawJob, SearchQuery
from app.sources.http import PoliteHttp, make_client
from tests.sources.helpers import load_fixture

NOW = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)
ANYTHING = SearchDefaults(max_age_days=None)  # no filters except the keyword
GREENHOUSE = load_fixture("greenhouse.json")


def routed_http(routes: dict[str, httpx.Response]) -> PoliteHttp:
    """Answers each URL path from `routes`; anything else is a 404."""

    def handler(request: httpx.Request) -> httpx.Response:
        return routes.get(request.url.path, httpx.Response(404))

    return PoliteHttp(make_client(httpx.MockTransport(handler)), sleep=lambda _: None)


def test_build_sources_makes_one_adapter_per_company() -> None:
    companies = CompanyBoards(
        greenhouse={"stripe": "Stripe"}, lever={"zoox": "Zoox"}, ashby={"ramp": "Ramp"}
    )
    labels = [source.label for source in build_sources(companies, routed_http({}))]
    assert labels == ["greenhouse:stripe", "lever:zoox", "ashby:ramp"]


def test_one_failing_board_does_not_stop_the_others() -> None:
    http = routed_http(
        {"/v1/boards/discord/jobs": httpx.Response(200, json=GREENHOUSE)}
    )  # "typo" gets a 404
    companies = CompanyBoards(greenhouse={"typo": "Typo Inc", "discord": "Discord"})
    report = collect(
        build_sources(companies, http), SearchQuery(keywords=["engineer"]), ANYTHING, NOW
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
    sources = build_sources(CompanyBoards(greenhouse={"discord": "Discord"}), http)
    report = collect(sources, SearchQuery(keywords=["engineer"]), ANYTHING, NOW)
    (result,) = report.results
    assert (result.fetched, result.skipped, result.kept) == (4, 1, 2)


class BuggySource:
    """An adapter with a bug: fetch raises something that isn't a SourceError."""

    name = "buggy"
    label = "buggy:acme"

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        raise ZeroDivisionError("oops")

    def normalize(self, raw: RawJob) -> Job:
        raise AssertionError("never called")


class BrokenNormalizeSource:
    """An adapter whose normalize() has a bug that isn't a validation error."""

    name = "broken"
    label = "broken:acme"

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        return [RawJob(source="broken", board="acme", company="Acme", payload={}, fetched_at=NOW)]

    def normalize(self, raw: RawJob) -> Job:
        raise AttributeError("'NoneType' object has no attribute 'strip'")


def test_a_bug_in_normalize_skips_the_job_not_the_run() -> None:
    http = routed_http({"/v1/boards/d/jobs": httpx.Response(200, json=GREENHOUSE)})
    sources = [BrokenNormalizeSource(), *build_sources(CompanyBoards(greenhouse={"d": "D"}), http)]
    report = collect(sources, SearchQuery(keywords=["engineer"]), ANYTHING, NOW)
    assert (report.results[0].fetched, report.results[0].skipped) == (1, 1)
    assert report.results[1].kept == 2


def test_a_bug_in_one_adapter_does_not_stop_the_run() -> None:
    http = routed_http({"/v1/boards/d/jobs": httpx.Response(200, json=GREENHOUSE)})
    sources = [BuggySource(), *build_sources(CompanyBoards(greenhouse={"d": "D"}), http)]
    report = collect(sources, SearchQuery(keywords=["engineer"]), ANYTHING, NOW)
    assert report.results[0].error == "unexpected ZeroDivisionError: oops"
    assert report.results[1].kept == 2


def test_rejections_are_counted_by_reason() -> None:
    http = routed_http({"/v1/boards/d/jobs": httpx.Response(200, json=GREENHOUSE)})
    sources = build_sources(CompanyBoards(greenhouse={"d": "D"}), http)
    report = collect(sources, SearchQuery(keywords=["engineer"]), ANYTHING, NOW)
    assert report.rejected == {"keyword not in title": 1}  # "Senior Stock Administrator"


def test_jobs_are_sorted_newest_first() -> None:
    http = routed_http({"/v1/boards/d/jobs": httpx.Response(200, json=GREENHOUSE)})
    sources = build_sources(CompanyBoards(greenhouse={"d": "D"}), http)
    report = collect(sources, SearchQuery(keywords=["engineer"]), ANYTHING, NOW)
    dates = [job.posted_at for job in report.jobs]
    assert dates == sorted(dates, reverse=True)


def test_progress_callback_gets_every_board() -> None:
    http = routed_http({})
    sources = build_sources(CompanyBoards(greenhouse={"a": "A", "b": "B"}), http)
    seen: list[str] = []
    collect(
        sources,
        SearchQuery(keywords=["x"]),
        ANYTHING,
        NOW,
        on_result=lambda r: seen.append(r.label),
    )
    assert seen == ["greenhouse:a", "greenhouse:b"]

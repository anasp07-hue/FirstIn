"""The Muse adapter: two saved live pages (2026-11-03, trimmed), and a fake API for paging."""

from datetime import UTC, datetime

import httpx
import pytest

from app.config import MuseConfig
from app.sources.base import FetchIncomplete, RawJob, SearchQuery, SourceError, SourceSkipped
from app.sources.muse import MuseSource
from tests.sources.helpers import FETCHED_AT, load_fixture, scripted_http

PAGES = load_fixture("muse.json")
CONFIG = MuseConfig(categories=["Software Engineering"], levels=["Internship"])
QUERY = SearchQuery(keywords=["intern"])


def paged(request: httpx.Request) -> httpx.Response:
    number = int(request.url.params["page"])
    if number >= len(PAGES):
        return httpx.Response(200, json={"page": number, "page_count": 2, "results": []})
    return httpx.Response(200, json=PAGES[number])


def source(http=None, config: MuseConfig = CONFIG, key: str | None = None) -> MuseSource:
    return MuseSource(http or scripted_http(paged)[0], config, key)


def raw(page: int, index: int) -> RawJob:
    return RawJob(source="muse", board="all", company="",
                  payload=PAGES[page]["results"][index], fetched_at=FETCHED_AT)  # fmt: skip


def test_normalize_a_job_in_several_cities() -> None:
    job = source().normalize(raw(0, 0))
    assert job.external_id == "22024069"
    assert job.title == "Summer 2027 Software Engineering Internship/Co-op"
    assert job.company == "SpaceX"
    assert job.location and job.location.startswith("Brownsville, TX / El Segundo, CA")
    assert job.url == (
        "https://www.themuse.com/jobs/spacex/summer-2027-software-engineering-internshipcoop"
    )
    assert job.employment_type == "internship"
    assert job.remote is None
    assert job.posted_at == datetime(2026, 11, 3, 18, 37, 59, tzinfo=UTC)
    assert job.description.startswith("SpaceX was founded") and "<p>" not in job.description


def test_a_flexible_remote_job() -> None:
    job = source().normalize(raw(0, 1))
    assert job.location == "Flexible / Remote" and job.remote is True


def test_the_internship_level_decides_the_type_when_the_title_does_not() -> None:
    payload = dict(PAGES[1]["results"][0], name="Engineering Summer Program")
    job = source().normalize(
        RawJob(source="muse", board="all", company="", payload=payload, fetched_at=FETCHED_AT)
    )
    assert job.employment_type == "internship"
    other = dict(payload, levels=[{"name": "Entry Level"}])
    job = source().normalize(
        RawJob(source="muse", board="all", company="", payload=other, fetched_at=FETCHED_AT)
    )
    assert job.employment_type is None  # seniority isn't a job type; the LLM may decide


def test_fetch_reads_every_page_with_the_filters() -> None:
    http, seen = scripted_http(paged)
    config = CONFIG.model_copy(update={"locations": ["New York, NY", "Flexible / Remote"]})
    raws = source(http, config).fetch(QUERY)
    assert [r.url.params["page"] for r in seen] == ["0", "1"]
    params = seen[0].url.params
    assert params.get_list("category") == ["Software Engineering"]
    assert params.get_list("level") == ["Internship"]
    assert params.get_list("location") == ["New York, NY", "Flexible / Remote"]
    assert "api_key" not in params and "descending" not in params
    assert len(raws) == 3


def test_the_key_is_sent_only_when_set() -> None:
    http, seen = scripted_http(paged)
    source(http, key="muse-key").fetch(QUERY)
    assert seen[0].url.params["api_key"] == "muse-key"


def test_nothing_configured_skips_without_a_request() -> None:
    http, seen = scripted_http(paged)
    with pytest.raises(SourceSkipped, match="set sources.muse.categories or levels"):
        source(http, MuseConfig()).fetch(QUERY)
    assert seen == []


def test_a_capped_read_is_incomplete() -> None:
    http, seen = scripted_http(paged)
    with pytest.raises(FetchIncomplete) as caught:
        source(http, CONFIG.model_copy(update={"max_pages": 1})).fetch(QUERY)
    assert len(seen) == 1 and len(caught.value.raws) == 2
    assert caught.value.reason.startswith("read 1 of 2 pages")


def test_a_failed_second_page_keeps_the_first() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return paged(request) if request.url.params["page"] == "0" else httpx.Response(503)

    http, _ = scripted_http(answer)
    with pytest.raises(FetchIncomplete) as caught:
        source(http).fetch(QUERY)
    assert len(caught.value.raws) == 2 and "1 of 2 pages" in caught.value.reason


def test_a_failed_first_page_is_a_failure() -> None:
    http, _ = scripted_http(lambda _: httpx.Response(403))
    with pytest.raises(SourceError, match="HTTP 403"):
        source(http).fetch(QUERY)


def test_search_settings_change_with_the_filters_not_their_order() -> None:
    a = source(config=MuseConfig(categories=["Data Science", "Software Engineering"]))
    b = source(config=MuseConfig(categories=["Software Engineering", "Data Science"]))
    c = source(config=MuseConfig(categories=["Data Science"]))
    assert a.search_settings == b.search_settings != c.search_settings
    assert a.budget is None and a.full_listing is False

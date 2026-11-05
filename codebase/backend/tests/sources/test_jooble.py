"""Jooble adapter: a saved live response (2026-11-03; one job's company blanked), and a fake API.
The key is in Jooble's URL path, so these also check it never reaches an error."""

import json
from datetime import UTC, datetime

import httpx
import pytest

from app.config import JoobleConfig
from app.sources.base import FetchIncomplete, RawJob, SearchQuery, SourceError, SourceSkipped
from app.sources.budget import CallBudget
from app.sources.jooble import JoobleSource
from tests.sources.helpers import FETCHED_AT, load_fixture, scripted_http

FIXTURE = load_fixture("jooble.json")
KEY = "test-k3y"


def source(http=None, config: JoobleConfig | None = None, budget: CallBudget | None = None,
           key: str | None = KEY) -> JoobleSource:  # fmt: skip
    http = http or scripted_http(lambda _: httpx.Response(200, json=FIXTURE))[0]
    return JoobleSource(http, config or JoobleConfig(), key, budget)


def raw(index: int) -> RawJob:
    return RawJob(source="jooble", board="all", company="", payload=FIXTURE["jobs"][index],
                  fetched_at=FETCHED_AT)  # fmt: skip


def page(n: int, start: int = 0) -> httpx.Response:
    jobs = [dict(FIXTURE["jobs"][0], id=start + i) for i in range(n)]
    return httpx.Response(200, json={"totalCount": 999, "jobs": jobs})


def test_normalize() -> None:
    job = source().normalize(raw(0))
    assert job.external_id == "7352596487296724747"
    assert job.title == "Summer Software Engineer Intern, CPU Profiler - Redmond"
    assert job.company == "Nintendo of America Inc"
    assert job.location == "Redmond, WA, US"  # the key's country, so "US" filters match
    assert job.url.startswith("https://jooble.org/away/7352596487296724747")
    assert job.employment_type == "internship"
    assert "<b>" not in job.description and "Software Engineer Intern" in job.description
    assert job.posted_at == datetime(2026, 11, 2, 12, 21, 4, 200000, tzinfo=UTC)  # read as UTC
    assert (job.salary_min, job.salary_currency) == (None, None)  # free text, dropped


def test_negative_ids_and_entities_in_the_snippet() -> None:
    job = source().normalize(raw(1))
    assert job.external_id == "-2284718170990385570"
    assert "&nbsp;" not in job.description and job.salary_min is None  # "$104k - $166k"


def test_a_blank_company_is_rejected() -> None:
    with pytest.raises(ValueError, match="no company"):
        source().normalize(raw(2))


@pytest.mark.parametrize(
    ("country", "location", "expected"),
    [("US", "Austin, TX", "Austin, TX, US"), ("US", "Remote, US", "Remote, US"),
     ("", "Austin, TX", "Austin, TX"), ("US", "", None)],
)  # fmt: skip
def test_the_country_is_added_once(country: str, location: str, expected: str | None) -> None:
    payload = dict(FIXTURE["jobs"][0], location=location)
    job = source(config=JoobleConfig(country=country)).normalize(
        RawJob(source="jooble", board="all", company="", payload=payload, fetched_at=FETCHED_AT)
    )
    assert job.location == expected


def test_fetch_posts_one_search_per_keyword_with_the_key_in_the_path() -> None:
    http, seen = scripted_http(lambda _: httpx.Response(200, json=FIXTURE))
    config = JoobleConfig(location="Chicago", max_keywords=2)
    raws = source(http, config).fetch(SearchQuery(keywords=["a", "b", "c"]))
    assert [request.method for request in seen] == ["POST", "POST"]
    assert seen[0].url.path == f"/api/{KEY}"
    assert json.loads(seen[0].content) == {
        "keywords": "a", "location": "Chicago", "page": "1", "ResultOnPage": "50",
    }  # fmt: skip
    assert json.loads(seen[1].content)["keywords"] == "b"
    assert len(raws) == 3


def test_full_pages_continue_up_to_max_pages() -> None:
    http, seen = scripted_http(lambda r: page(50, start=int(json.loads(r.content)["page"]) * 100))
    raws = source(http, JoobleConfig(max_pages=2)).fetch(SearchQuery(keywords=["x"]))
    assert [json.loads(r.content)["page"] for r in seen] == ["1", "2"] and len(raws) == 100


def test_no_key_skips_without_a_request() -> None:
    http, seen = scripted_http(lambda _: page(1))
    with pytest.raises(SourceSkipped, match="no JOOBLE_API_KEY in .env"):
        source(http, key=None).fetch(SearchQuery(keywords=["x"]))
    assert seen == []


def test_the_lifetime_budget_stops_calls() -> None:
    budget = CallBudget(daily_limit=5, total_limit=450)
    budget.start(used_today=0, used_total=449)
    http, seen = scripted_http(lambda r: page(1, start=len(json.loads(r.content)["keywords"])))
    with pytest.raises(FetchIncomplete) as caught:
        source(http, budget=budget).fetch(SearchQuery(keywords=["a", "bb"]))
    assert len(seen) == 1 and len(caught.value.raws) == 1
    assert "lifetime call budget of 450 used up" in caught.value.reason


@pytest.mark.parametrize("status", [403, 404, 500])
def test_the_key_never_appears_in_an_error(status: int) -> None:
    http, _ = scripted_http(lambda _: httpx.Response(status), secrets=[KEY])
    with pytest.raises(SourceError) as caught:
        source(http).fetch(SearchQuery(keywords=["x"]))
    assert KEY not in str(caught.value) and "/api/***" in str(caught.value)


def test_the_key_never_appears_in_the_source_repr_or_label() -> None:
    jooble = source()
    assert KEY not in jooble.label and KEY not in jooble.search_settings


def test_an_internship_search_asks_jooble_for_interns() -> None:
    http, seen = scripted_http(lambda _: page(1))
    source(http).fetch(SearchQuery(keywords=["backend"], job_types=["internship"]))
    assert json.loads(seen[0].content)["keywords"] == "backend intern"

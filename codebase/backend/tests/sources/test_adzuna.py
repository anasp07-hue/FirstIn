"""Adzuna adapter: a saved live response (2026-11-03, keys scrubbed), and a fake API for fetch."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.config import AdzunaConfig
from app.sources.adzuna import AdzunaSource, _Job, _job_type, max_days_old
from app.sources.base import FetchIncomplete, RawJob, SearchQuery, SourceError, SourceSkipped
from app.sources.budget import CallBudget
from tests.sources.helpers import FETCHED_AT, load_fixture, scripted_http

FIXTURE = load_fixture("adzuna.json")
NOW = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)


def source(http=None, config: AdzunaConfig | None = None, budget: CallBudget | None = None,
           keys: tuple[str | None, str | None] = ("id-1", "key-1")) -> AdzunaSource:  # fmt: skip
    http = http or scripted_http(lambda _: httpx.Response(200, json=FIXTURE))[0]
    return AdzunaSource(http, config or AdzunaConfig(), keys[0], keys[1], budget)


def raw(index: int) -> RawJob:
    return RawJob(
        source="adzuna", board="us", company="", payload=FIXTURE["results"][index],
        fetched_at=FETCHED_AT,
    )  # fmt: skip


def page(n: int, start: int = 0) -> httpx.Response:
    """A page of `n` made-up results with ids start, start+1, ..."""
    jobs = [dict(FIXTURE["results"][1], id=str(start + i)) for i in range(n)]
    return httpx.Response(200, json={"count": 999, "results": jobs})


def test_normalize_a_job_with_a_real_salary() -> None:
    job = source().normalize(raw(1))
    assert job.external_id == "5951410790"
    assert job.title.startswith("Software Engineer: Intern Opportunities")
    assert job.company == "Microsoft"
    assert job.location == "Redmond, Washington, US"  # from `area`, without the county
    assert job.url.startswith("https://www.adzuna.com/details/5951410790")
    assert (job.salary_min, job.salary_max, job.salary_currency) == (68280, 134520, "USD")
    assert job.employment_type == "internship"  # the title wins over contract_type "contract"
    assert job.posted_at == datetime(2026, 11, 3, 0, 38, 32, tzinfo=UTC)
    assert job.remote is None  # Adzuna doesn't say; "not mentioned" isn't "not remote"
    assert job.description.startswith("Overview Come build community")


def test_adzunas_estimated_salaries_are_dropped() -> None:
    job = source().normalize(raw(0))
    assert (job.salary_min, job.salary_max, job.salary_currency) == (None, None, None)
    assert job.location == "Mcmicken Heights, Washington, US"


def test_a_state_only_area_and_remote_in_the_title() -> None:
    job = source().normalize(raw(2))
    assert job.location == "Virginia, US" and job.remote is True


def test_an_unknown_countrys_salaries_are_dropped() -> None:
    job = source(config=AdzunaConfig(country="xx")).normalize(raw(1))
    assert job.salary_min is None and job.salary_currency is None


def test_a_job_without_a_company_is_rejected() -> None:
    payload = dict(FIXTURE["results"][1], company={})
    with pytest.raises(ValueError, match="no company"):
        source().normalize(RawJob(source="adzuna", board="us", company="", payload=payload,
                                  fetched_at=FETCHED_AT))  # fmt: skip


@pytest.mark.parametrize(
    ("contract_type", "contract_time", "label"),
    [
        ("contract", "full_time", "contract"),
        ("permanent", "part_time", "part_time"),  # "permanent" alone would hide part-time
        ("permanent", "full_time", "full_time"),
        ("permanent", None, "permanent"),
        (None, None, None),
    ],
)
def test_job_type_label(
    contract_type: str | None, contract_time: str | None, label: str | None
) -> None:
    job = _Job(id="1", title="Data Analyst", redirect_url="https://a.example",
               contract_type=contract_type, contract_time=contract_time)  # fmt: skip
    assert _job_type(job) == label


def test_fetch_sends_one_title_query_per_keyword() -> None:
    http, seen = scripted_http(lambda _: httpx.Response(200, json=FIXTURE))
    query = SearchQuery(
        keywords=["software engineer", "data analyst"], since=NOW - timedelta(days=2)
    )
    raws = source(http).fetch(query)
    assert [r.url.params["title_only"] for r in seen] == ["software engineer", "data analyst"]
    params = seen[0].url.params
    assert seen[0].url.path == "/v1/api/jobs/us/search/1"
    assert (params["app_id"], params["app_key"]) == ("id-1", "key-1")
    assert (params["sort_by"], params["results_per_page"]) == ("date", "50")
    assert int(params["max_days_old"]) >= 2
    assert len(raws) == 3  # the same three jobs from both keywords, kept once


def test_no_since_date_sends_no_date_filter() -> None:
    http, seen = scripted_http(lambda _: httpx.Response(200, json=FIXTURE))
    source(http).fetch(SearchQuery(keywords=["x"]))
    assert "max_days_old" not in seen[0].url.params


@pytest.mark.parametrize(
    ("ago", "days"),
    [(timedelta(hours=1), 1), (timedelta(days=2), 2), (timedelta(days=2, hours=1), 3)],
)
def test_max_days_old_rounds_up(ago: timedelta, days: int) -> None:
    assert max_days_old(NOW - ago, NOW) == days


def test_full_pages_go_on_to_the_next_page_up_to_the_cap() -> None:
    http, seen = scripted_http(lambda r: page(50, start=int(r.url.path.rsplit("/", 1)[1]) * 100))
    raws = source(http, AdzunaConfig(max_pages=2)).fetch(SearchQuery(keywords=["x"]))
    assert [r.url.path.rsplit("/", 1)[1] for r in seen] == ["1", "2"] and len(raws) == 100


def test_the_keyword_cap_keeps_the_first_keywords() -> None:
    http, seen = scripted_http(lambda _: page(1))
    source(http, AdzunaConfig(max_keywords=2)).fetch(SearchQuery(keywords=["a", "b", "c"]))
    assert [r.url.params["title_only"] for r in seen] == ["a", "b"]


def test_missing_keys_skip_the_source_without_a_request() -> None:
    http, seen = scripted_http(lambda _: page(1))
    for keys in [(None, "k"), ("i", None), (None, None)]:
        with pytest.raises(SourceSkipped, match="no ADZUNA_APP_ID / ADZUNA_APP_KEY in .env"):
            source(http, keys=keys).fetch(SearchQuery(keywords=["x"]))
    assert seen == []


def test_every_call_spends_from_the_budget() -> None:
    budget = CallBudget(daily_limit=10)
    http, seen = scripted_http(lambda _: page(1))
    source(http, budget=budget).fetch(SearchQuery(keywords=["a", "b", "c"]))
    assert budget.made == 3 == len(seen)


def test_a_budget_spent_partway_keeps_what_was_found() -> None:
    budget = CallBudget(daily_limit=2)
    http, _ = scripted_http(lambda r: page(1, start=len(r.url.params["title_only"])))
    with pytest.raises(FetchIncomplete) as caught:
        source(http, budget=budget).fetch(SearchQuery(keywords=["a", "bb", "ccc"]))
    assert len(caught.value.raws) == 2
    assert caught.value.reason.startswith("stopped after 2 of 3 keywords: daily call budget of 2")


def test_a_later_failure_keeps_what_was_found_and_a_first_one_fails() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return page(1) if request.url.params["title_only"] == "a" else httpx.Response(500)

    http, _ = scripted_http(answer)
    with pytest.raises(FetchIncomplete):
        source(http).fetch(SearchQuery(keywords=["a", "b"]))
    with pytest.raises(SourceError, match="HTTP 500"):
        source(http).fetch(SearchQuery(keywords=["b", "a"]))


def test_the_key_never_appears_in_an_error() -> None:
    http, _ = scripted_http(lambda _: httpx.Response(401), secrets=["id-1", "key-1"])
    with pytest.raises(SourceError) as caught:
        source(http).fetch(SearchQuery(keywords=["x"]))
    assert "key-1" not in str(caught.value) and "id-1" not in str(caught.value)


def test_an_unexpected_shape_is_a_source_error() -> None:
    http, _ = scripted_http(lambda _: httpx.Response(200, json={"error": "nope"}))
    with pytest.raises(SourceError, match="unexpected response shape from adzuna:us"):
        source(http).fetch(SearchQuery(keywords=["x"]))


def test_board_label_and_search_settings_follow_the_country() -> None:
    adzuna = source(config=AdzunaConfig(country="gb"))
    assert (adzuna.board, adzuna.label, adzuna.search_settings) == (
        "gb",
        "adzuna:gb",
        "country=gb max_pages=2",
    )
    assert adzuna.full_listing is False


@pytest.mark.parametrize(
    ("area", "expected"),
    [
        (["US", "Washington", "King County", "Redmond"], "Redmond, Washington, US"),
        (["US", "Washington", "King County"], "Washington, US"),  # no place below the county
        (["US", "California", "San Francisco"], "San Francisco, California, US"),
        (["US", "Louisiana", "Orleans Parish"], "Louisiana, US"),
        (["US"], "US"),
    ],
)
def test_location_from_area(area: list[str], expected: str) -> None:
    from app.sources.adzuna import _Location, _location

    assert _location(_Location(area=area)) == expected


def test_results_without_ids_are_all_kept_for_the_runner_to_count() -> None:
    broken = [{"title": "no id"}, {"title": "no id either"}]
    http, _ = scripted_http(lambda _: httpx.Response(200, json={"results": broken}))
    raws = source(http).fetch(SearchQuery(keywords=["x"]))
    assert len(raws) == 2


def test_a_turned_off_source_makes_no_request() -> None:
    http, seen = scripted_http(lambda _: page(1))
    with pytest.raises(SourceSkipped, match="sources.adzuna.enabled"):
        source(http, AdzunaConfig(enabled=False)).fetch(SearchQuery(keywords=["x"]))
    assert seen == []


def test_an_internship_search_asks_adzuna_for_interns() -> None:
    http, seen = scripted_http(lambda _: page(1))
    query = SearchQuery(keywords=["software engineer", "swe intern"], job_types=["internship"])
    source(http).fetch(query)
    assert [r.url.params["title_only"] for r in seen] == ["software engineer intern", "swe intern"]

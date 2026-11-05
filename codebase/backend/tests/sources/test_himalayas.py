"""Himalayas' remote-job search: keywords sent, expired jobs dropped, key optional (Stage 9c)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from app.config import HimalayasConfig, SearchDefaults
from app.ingest.run import process_board
from app.sources.base import FetchIncomplete, Listing, SearchQuery, SourceError, SourceSkipped
from app.sources.himalayas import HimalayasSource
from app.sources.search import SearchSource
from tests.sources.helpers import load_fixture, scripted_http

FIXTURE = load_fixture("himalayas.json")
NOW = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)
ANYTHING = SearchDefaults(max_age_days=None)
KEY = "hk_s3cr3t+key"
INTERNS = SearchQuery(keywords=["software engineer"], job_types=["internship"])


def page(jobs: list[dict[str, Any]]) -> httpx.Response:
    return httpx.Response(
        200, json={**{k: v for k, v in FIXTURE.items() if k != "jobs"}, "jobs": jobs}
    )


def source(
    answer: Any = None, config: HimalayasConfig | None = None, key: str | None = None
) -> tuple[HimalayasSource, list[httpx.Request]]:
    http, seen = scripted_http(answer or (lambda _: page(FIXTURE["jobs"])), secrets=[KEY])
    return HimalayasSource(http, config or HimalayasConfig(max_pages=1), key), seen


def listings() -> dict[str, Listing]:
    himalayas, _ = source()
    return {
        listing.title: listing for listing in map(himalayas.normalize, himalayas.fetch(INTERNS))
    }


def test_it_is_a_search_source() -> None:
    himalayas, _ = source()
    assert isinstance(himalayas, SearchSource) and not himalayas.full_listing


def test_the_keyword_and_job_type_are_sent() -> None:
    himalayas, seen = source()
    himalayas.fetch(INTERNS)
    params = seen[0].url.params
    assert (params["q"], params["employment_type"], params["sort"], params["page"]) == (
        "software engineer", "Intern", "recent", "1",
    )  # fmt: skip
    assert "Authorization" not in seen[0].headers  # keyless by default


def test_no_job_type_filter_for_a_search_of_several_types() -> None:
    himalayas, seen = source()
    himalayas.fetch(SearchQuery(keywords=["x"], job_types=["internship", "full-time"]))
    assert "employment_type" not in seen[0].url.params


def test_fields_are_mapped() -> None:
    job = listings()["DevOps Engineer Intern"]
    assert job.company == "General Dynamics Mission Systems"
    assert job.location == "United States" and job.remote is True
    assert job.employment_type == "internship"
    assert job.url.startswith("https://himalayas.app/companies/") and "utm_source=api" in job.url
    assert job.external_id.startswith("https://himalayas.app/companies/")
    assert job.posted_at == datetime.fromtimestamp(1793764404, UTC)
    assert job.description and "<" not in job.description
    assert (job.salary_min, job.salary_currency) == (None, None)


def test_only_annual_salaries_are_kept() -> None:
    jobs = listings()
    tester = jobs["Quality Assurance Tester/Test Engineer Manual and Automation"]
    assert (tester.salary_min, tester.salary_max, tester.salary_currency) == (86000, 138000, "USD")
    hourly = jobs["Principal / Lead Systems Engineer"]
    assert (hourly.salary_min, hourly.salary_currency) == (None, None)


def test_expired_jobs_are_left_out() -> None:
    assert "Expired Engineer Intern" not in listings()


def test_several_countries_are_joined() -> None:
    job = next(j for t, j in listings().items() if t.startswith("AI Automation"))
    assert job.location and job.location.startswith("Albania / Andorra / Austria")


def test_pages_stop_at_a_short_page() -> None:
    himalayas, seen = source(config=HimalayasConfig(max_pages=3))
    himalayas.fetch(INTERNS)  # the fixture page has 5 jobs, fewer than 20
    assert len(seen) == 1


def test_pages_stop_when_a_whole_page_is_older_than_the_since_date() -> None:
    full = (FIXTURE["jobs"] * 4)[:20]
    himalayas, seen = source(lambda _: page(full), config=HimalayasConfig(max_pages=3))
    later = NOW + timedelta(days=2)
    himalayas.fetch(INTERNS.model_copy(update={"since": later}))  # every job is older
    assert len(seen) == 1
    himalayas, seen = source(lambda _: page(full), config=HimalayasConfig(max_pages=3))
    himalayas.fetch(INTERNS)  # no since-date: every page up to max_pages
    assert len(seen) == 3


def test_a_failure_after_the_first_page_keeps_what_was_found() -> None:
    full = (FIXTURE["jobs"] * 4)[:20]
    answers = iter([page(full), httpx.Response(404)])
    himalayas, _ = source(lambda _: next(answers), config=HimalayasConfig(max_pages=2))
    with pytest.raises(FetchIncomplete) as caught:
        himalayas.fetch(INTERNS)
    assert caught.value.raws and "0 of 1 keywords" in caught.value.reason


def test_the_key_goes_in_a_header_and_never_into_errors() -> None:
    himalayas, seen = source(lambda _: httpx.Response(403), key=KEY)
    with pytest.raises(SourceError) as caught:
        himalayas.fetch(INTERNS)
    assert seen[0].headers["Authorization"] == f"Bearer {KEY}"
    assert KEY not in str(caught.value) and KEY not in str(seen[0].url)


def test_turned_off_is_not_run() -> None:
    himalayas, seen = source(config=HimalayasConfig(enabled=False))
    with pytest.raises(SourceSkipped, match="sources.himalayas.enabled"):
        himalayas.fetch(INTERNS)
    assert seen == []


def test_only_max_keywords_are_searched() -> None:
    himalayas, seen = source(config=HimalayasConfig(max_keywords=2, max_pages=1))
    himalayas.fetch(SearchQuery(keywords=["a", "b", "c"]))
    assert [request.url.params["q"] for request in seen] == ["a", "b"]


def test_an_unexpected_shape_is_an_error() -> None:
    himalayas, _ = source(lambda _: httpx.Response(200, json=[1, 2]))
    result = process_board(himalayas, INTERNS, ANYTHING, NOW)
    assert result.error == "unexpected response shape from himalayas:all"


def test_the_key_is_read_from_env_settings_and_scrubbed() -> None:
    from pydantic import SecretStr

    from app.settings import EnvSettings
    from app.sources.keys import SourceKeys

    settings = EnvSettings.model_construct(himalayas_api_key=SecretStr(f"  {KEY} "))
    keys = SourceKeys.from_settings(settings)
    assert keys.himalayas_api_key == KEY and KEY in keys.secrets()
    assert KEY not in repr(keys)


def test_a_small_salary_without_a_period_is_not_taken_as_yearly() -> None:
    himalayas, _ = source()
    raw = himalayas.fetch(INTERNS)[0]
    payload = {
        **raw.payload,
        "minSalary": 150,
        "maxSalary": 300,
        "salaryPeriod": None,
        "currency": "USD",
    }
    job = himalayas.normalize(raw.model_copy(update={"payload": payload}))
    assert (job.salary_min, job.salary_currency) == (None, None)

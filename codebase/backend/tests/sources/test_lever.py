from datetime import UTC, datetime

import httpx
import pytest

from app.sources.base import SearchQuery, SourceError
from app.sources.lever import LeverSource
from tests.sources.helpers import fake_http, load_fixture, raw_job

JOBS = load_fixture("lever.json")
source = LeverSource(http=None, board="acme", company="Acme")  # type: ignore[arg-type]


def normalize(index: int):
    return source.normalize(raw_job("lever", JOBS[index]))


def test_fields_are_mapped() -> None:
    job = normalize(0)
    assert job.source == "lever"
    assert job.external_id == "7980e9a3-99f3-4988-ae6d-355c9199d8fb"
    assert job.url == "https://jobs.lever.co/zoox/7980e9a3-99f3-4988-ae6d-355c9199d8fb"
    assert job.title == "Body Structures Engineer"
    assert job.company == "Acme"
    assert job.location == "Foster City, CA"
    assert job.employment_type == "full-time"


def test_created_at_epoch_milliseconds_become_utc() -> None:
    # createdAt: 1789072867958 ms since 1970
    assert normalize(0).posted_at == datetime(2026, 9, 10, 20, 41, 7, 958000, tzinfo=UTC)


def test_yearly_salary_is_kept() -> None:
    job = normalize(0)
    assert (job.salary_min, job.salary_max, job.salary_currency) == (170000, 204000, "USD")


def test_hourly_wage_is_not_a_salary() -> None:
    job = normalize(1)  # $52-64 per hour
    assert (job.salary_min, job.salary_max, job.salary_currency) == (None, None, None)


def test_an_hourly_rate_with_cents_does_not_lose_the_job() -> None:
    # Regression: salaryRange min/max were ints, so 18.5 failed the whole job (774 jobs skipped
    # in one refresh). Hourly rates are still not salaries.
    payload = dict(JOBS[1], salaryRange={**JOBS[1]["salaryRange"], "min": 18.5, "max": 20.1})
    job = source.normalize(raw_job("lever", payload))
    assert job.title and job.salary_min is None


def test_a_yearly_salary_with_cents_is_rounded() -> None:
    payload = dict(JOBS[0], salaryRange={**JOBS[0]["salaryRange"], "min": 85000.5, "max": 99999.4})
    job = source.normalize(raw_job("lever", payload))
    assert (job.salary_min, job.salary_max) == (85000, 99999)


def test_permanent_commitment_is_full_time() -> None:
    assert normalize(3).employment_type == "full-time"  # Spotify says "Permanent"


def test_all_locations_are_joined() -> None:
    assert normalize(3).location == "London / Stockholm"


@pytest.mark.parametrize(
    ("index", "remote"),
    [(0, False), (2, True), (3, False)],
    ids=["onsite", "remote", "hybrid"],
)
def test_remote_comes_from_workplace_type(index: int, remote: bool) -> None:
    assert normalize(index).remote is remote


@pytest.mark.parametrize(
    ("location", "remote"),
    [("Remote - US", True), ("Austin, TX", None)],
    ids=["says-remote", "unknown"],
)
def test_unspecified_workplace_falls_back_to_location(location: str, remote: bool | None) -> None:
    categories = {**JOBS[0]["categories"], "location": location, "allLocations": [location]}
    payload = {**JOBS[0], "workplaceType": "unspecified", "categories": categories}
    assert source.normalize(raw_job("lever", payload)).remote is remote


def test_description_includes_every_section_as_plain_text() -> None:
    description = normalize(3).description
    assert description.startswith("We design Spotify’s consumer experience")
    for section in JOBS[3]["lists"]:
        assert section["text"].strip() in description  # e.g. "What You'll Do"
    assert "Spotify is an equal opportunity employer" in description  # from `additional`
    assert "<" not in description


def test_fetch_sends_mode_json() -> None:
    http, seen = fake_http(httpx.Response(200, json=JOBS))
    raws = LeverSource(http, board="zoox", company="Zoox").fetch(SearchQuery(keywords=["x"]))
    assert len(raws) == len(JOBS)
    assert str(seen[0].url) == "https://api.lever.co/v0/postings/zoox?mode=json"


def test_fetch_rejects_an_unexpected_shape() -> None:
    http, _ = fake_http(httpx.Response(200, json={"ok": False, "error": "Document not found"}))
    with pytest.raises(SourceError, match="unexpected response shape from lever:acme"):
        LeverSource(http, board="acme", company="Acme").fetch(SearchQuery(keywords=["x"]))


def test_empty_board_is_not_an_error() -> None:
    http, _ = fake_http(httpx.Response(200, json=[]))
    assert LeverSource(http, board="acme", company="Acme").fetch(SearchQuery(keywords=["x"])) == []

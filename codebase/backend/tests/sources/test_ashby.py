from datetime import UTC, datetime

import httpx
import pytest

from app.sources.ashby import AshbySource
from app.sources.base import SearchQuery, SourceError
from tests.sources.helpers import fake_http, load_fixture, raw_job

BOARD = load_fixture("ashby.json")
JOBS = BOARD["jobs"]
source = AshbySource(http=None, board="acme", company="Acme")  # type: ignore[arg-type]


def normalize(index: int):
    return source.normalize(raw_job("ashby", JOBS[index]))


def test_fields_are_mapped() -> None:
    job = normalize(0)
    assert job.source == "ashby"
    assert job.external_id == "34413f8d-26bf-4bbc-8ade-eb309a0e2245"
    assert job.url == "https://jobs.ashbyhq.com/ramp/34413f8d-26bf-4bbc-8ade-eb309a0e2245"
    assert job.title == "Security Engineer, Cloud"  # the API's leading space is trimmed
    assert job.company == "Acme"
    assert job.posted_at == datetime(2026, 4, 7, 17, 12, 35, 753000, tzinfo=UTC)


def test_primary_and_secondary_locations_are_joined() -> None:
    assert normalize(0).location == (
        "New York, NY (HQ) / Remote (Canada) / Remote (US) / Miami, FL"
    )


@pytest.mark.parametrize(
    ("index", "remote"),
    [(0, True), (1, False), (2, False), (3, True)],
    ids=["hybrid-with-remote-location", "onsite", "hybrid-office-only", "remote"],
)
def test_remote_uses_workplace_type_not_the_is_remote_flag(index: int, remote: bool) -> None:
    # Jobs 0 and 2 both have isRemote: true, but only job 0 lists a remote location.
    assert normalize(index).remote is remote


def test_yearly_salary_is_picked_from_the_pay_components() -> None:
    job = normalize(1)  # equity + commission + salary in CAD
    assert (job.salary_min, job.salary_max, job.salary_currency) == (166600, 182000, "CAD")


def test_monthly_pay_is_not_a_salary() -> None:
    job = normalize(2)  # intern paid per month
    assert (job.salary_min, job.salary_max, job.salary_currency) == (None, None, None)


@pytest.mark.parametrize(("index", "employment_type"), [(0, "full-time"), (2, "internship")])
def test_employment_type_is_classified(index: int, employment_type: str) -> None:
    assert normalize(index).employment_type == employment_type


def test_description_is_plain_text() -> None:
    description = normalize(3).description
    assert description.startswith("At Linear, we're building")
    assert "<" not in description


def test_fetch_asks_for_compensation_and_drops_unlisted_jobs() -> None:
    unlisted = {**JOBS[0], "id": "hidden", "isListed": False}
    body = {**BOARD, "jobs": [*JOBS, unlisted]}
    http, seen = fake_http(httpx.Response(200, json=body))
    raws = AshbySource(http, board="ramp", company="Ramp").fetch(SearchQuery(keywords=["x"]))
    assert [raw.payload["id"] for raw in raws] == [job["id"] for job in JOBS]
    assert str(seen[0].url) == (
        "https://api.ashbyhq.com/posting-api/job-board/ramp?includeCompensation=true"
    )


def test_fetch_rejects_an_unexpected_shape() -> None:
    http, _ = fake_http(httpx.Response(200, json={"error": "nope"}))
    with pytest.raises(SourceError, match="unexpected response shape from ashby:acme"):
        AshbySource(http, board="acme", company="Acme").fetch(SearchQuery(keywords=["x"]))

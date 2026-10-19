from datetime import UTC, datetime

import httpx
import pytest

from app.sources.base import SearchQuery, SourceError
from app.sources.workable import WorkableSource
from tests.sources.helpers import fake_http, load_fixture, raw_job

ACCOUNT = load_fixture("workable.json")
JOBS = {job["shortcode"]: job for job in ACCOUNT["jobs"]}
source = WorkableSource(http=None, board="acme", company="Acme")  # type: ignore[arg-type]


def normalize(shortcode: str):
    return source.normalize(raw_job("workable", JOBS[shortcode]))


def test_fields_are_mapped() -> None:
    job = normalize("19A136F8E2")
    assert job.source == "workable"
    assert job.external_id == "19A136F8E2"
    assert job.url == "https://apply.workable.com/j/19A136F8E2"
    assert job.title == "Open-Source Machine Learning Engineer - US Remote"
    assert job.company == "Acme"
    assert job.location == "New York, New York, United States"
    assert job.employment_type == "full-time"
    assert (job.salary_min, job.salary_max, job.salary_currency) == (None, None, None)


def test_published_date_becomes_midnight_utc() -> None:
    assert normalize("19A136F8E2").posted_at == datetime(2026, 5, 29, tzinfo=UTC)


def test_the_id_is_the_shortcode() -> None:
    assert source.external_id(raw_job("workable", JOBS["B02DA69C8F"])) == "B02DA69C8F"


@pytest.mark.parametrize(
    ("shortcode", "location"),
    [("DB4D7C0EC8", "France"), ("407973D643", "Brazil"), ("B02DA69C8F", "Athens, Attica, Greece")],
    ids=["blank-city", "null-city", "full"],
)
def test_blank_location_parts_are_left_out(shortcode: str, location: str) -> None:
    assert normalize(shortcode).location == location


@pytest.mark.parametrize(
    ("shortcode", "remote"),
    [("19A136F8E2", True), ("407973D643", True), ("B02DA69C8F", False)],
    ids=["remote", "remote-no-city", "onsite"],
)
def test_remote_comes_from_telecommuting(shortcode: str, remote: bool) -> None:
    assert normalize(shortcode).remote is remote


def test_a_blank_employment_type_is_undecided() -> None:
    assert normalize("4FFDCB70B4").employment_type is None  # "Join Skroutz", type ""


def test_description_is_plain_text() -> None:
    text = normalize("19A136F8E2").description
    assert text.startswith("At Hugging Face, we're on a journey")
    assert "<" not in text


def test_fetch_asks_for_details_and_keeps_every_job() -> None:
    http, requests = fake_http(httpx.Response(200, json=ACCOUNT))
    raws = WorkableSource(http, "acme", "Acme").fetch(SearchQuery(keywords=["x"]))
    assert requests[0].url.path == "/api/v1/widget/accounts/acme"
    assert requests[0].url.params["details"] == "true"
    assert [raw.payload["shortcode"] for raw in raws] == list(JOBS)
    assert all(raw.company == "Acme" and not raw.listed_only for raw in raws)


def test_an_unknown_account_is_a_source_error() -> None:
    http, _ = fake_http(httpx.Response(404))
    with pytest.raises(SourceError, match="404"):
        WorkableSource(http, "acme", "Acme").fetch(SearchQuery(keywords=["x"]))


def test_an_unexpected_response_shape_is_a_source_error() -> None:
    http, _ = fake_http(httpx.Response(200, json=[{"title": "x"}]))
    with pytest.raises(SourceError, match="unexpected response shape"):
        WorkableSource(http, "acme", "Acme").fetch(SearchQuery(keywords=["x"]))

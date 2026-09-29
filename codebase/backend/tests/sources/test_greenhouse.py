from datetime import UTC, datetime

import httpx
import pytest
from pydantic import ValidationError

from app.sources.base import SearchQuery, SourceError
from app.sources.greenhouse import GreenhouseSource
from tests.sources.helpers import fake_http, load_fixture, raw_job

JOBS = load_fixture("greenhouse.json")["jobs"]
source = GreenhouseSource(http=None, board="acme", company="Acme")  # type: ignore[arg-type]


def normalize(index: int):
    return source.normalize(raw_job("greenhouse", JOBS[index]))


def test_fields_are_mapped() -> None:
    job = normalize(0)
    assert job.source == "greenhouse"
    assert job.external_id == "8700605002"  # an int in the API, always a str in Listing
    assert job.url == "https://job-boards.greenhouse.io/discord/jobs/8700605002"
    assert job.title == "Staff Software Engineer, Experimentation Platform"
    assert job.company == "Acme"  # the display name from config
    assert job.location == "Remote (U.S.)"


def test_posted_at_is_first_published_in_utc() -> None:
    # "2026-08-18T18:26:49-04:00" in the fixture
    assert normalize(0).posted_at == datetime(2026, 8, 18, 22, 26, 49, tzinfo=UTC)


def test_falls_back_to_updated_at_without_first_published() -> None:
    payload = {**JOBS[0], "first_published": None}
    job = source.normalize(raw_job("greenhouse", payload))
    assert job.posted_at == datetime(2026, 9, 11, 23, 25, 24, tzinfo=UTC)


@pytest.mark.parametrize(
    ("index", "remote"),
    [(0, True), (1, True), (2, None)],
    ids=["remote-only", "sf-or-remote", "two-cities-unknown"],
)
def test_remote_comes_from_the_location_text(index: int, remote: bool | None) -> None:
    assert normalize(index).remote is remote


def test_description_is_plain_text() -> None:
    description = normalize(0).description
    assert description.startswith("Discord has a highly engaged community")
    assert "<" not in description
    assert "&lt;" not in description
    assert "&amp;" not in description


def test_no_salary_and_job_type_only_from_the_title() -> None:
    job = normalize(0)
    assert (job.salary_min, job.salary_max, job.salary_currency) == (None, None, None)
    assert job.employment_type is None  # undecided: Greenhouse has no type field
    intern = source.normalize(
        raw_job("greenhouse", {**JOBS[0], "title": "Software Engineer Intern"})
    )
    assert intern.employment_type == "internship"


def test_missing_required_field_fails_loudly() -> None:
    payload = {key: value for key, value in JOBS[0].items() if key != "title"}
    with pytest.raises(ValidationError, match="title"):
        source.normalize(raw_job("greenhouse", payload))


def test_fetch_wraps_every_job_with_its_board() -> None:
    http, seen = fake_http(httpx.Response(200, json=load_fixture("greenhouse.json")))
    raws = GreenhouseSource(http, board="discord", company="Discord").fetch(
        SearchQuery(keywords=["x"])
    )
    assert [raw.payload["id"] for raw in raws] == [job["id"] for job in JOBS]
    assert {(raw.source, raw.board, raw.company) for raw in raws} == {
        ("greenhouse", "discord", "Discord")
    }
    assert str(seen[0].url) == (
        "https://boards-api.greenhouse.io/v1/boards/discord/jobs?content=true"
    )


def test_fetch_rejects_an_unexpected_shape() -> None:
    http, _ = fake_http(httpx.Response(200, json=["not", "a", "board"]))
    with pytest.raises(SourceError, match="unexpected response shape from greenhouse:acme"):
        GreenhouseSource(http, board="acme", company="Acme").fetch(SearchQuery(keywords=["x"]))

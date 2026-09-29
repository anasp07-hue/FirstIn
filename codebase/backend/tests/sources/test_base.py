"""The shared Listing model's own safety checks, which apply to every source."""

import pytest
from pydantic import ValidationError

from app.sources.greenhouse import GreenhouseSource
from app.sources.lever import LeverSource
from tests.sources.helpers import load_fixture, raw_job

JOB = load_fixture("greenhouse.json")["jobs"][0]
LEVER_JOB = load_fixture("lever.json")[0]
source = GreenhouseSource(http=None, board="acme", company="Acme")  # type: ignore[arg-type]


def test_terminal_control_characters_are_removed() -> None:
    # An ESC sequence in a title could rewrite lines when the CLI prints the table.
    payload = {**JOB, "title": "Engineer\x1b]0;pwned\x07\x1b[2K", "location": {"name": "NYC\x9b"}}
    job = source.normalize(raw_job("greenhouse", payload))
    assert job.title == "Engineer]0;pwned[2K"
    assert job.location == "NYC"


def test_description_keeps_newlines_but_drops_control_characters() -> None:
    payload = {**JOB, "content": "&lt;p&gt;One\x1b[31m&lt;/p&gt;&lt;p&gt;Two&lt;/p&gt;"}
    assert source.normalize(raw_job("greenhouse", payload)).description == "One[31m\n\nTwo"


@pytest.mark.parametrize(
    "url",
    ["javascript:alert(document.cookie)", "data:text/html,<script>x</script>", "//no-scheme.com"],
)
def test_listing_url_must_be_http(url: str) -> None:
    with pytest.raises(ValidationError, match="must be http"):
        source.normalize(raw_job("greenhouse", {**JOB, "absolute_url": url}))


def test_external_id_matches_normalize() -> None:
    raw = raw_job("greenhouse", JOB)
    assert source.external_id(raw) == source.normalize(raw).external_id


def test_external_id_works_when_the_rest_of_the_job_is_broken() -> None:
    # No URL: normalize() fails, but the id is still known, so the job isn't closed by mistake.
    raw = raw_job("greenhouse", {"id": 42, "title": "Engineer"})
    with pytest.raises(ValidationError):
        source.normalize(raw)
    assert source.external_id(raw) == "42"


@pytest.mark.parametrize("payload", [{}, {"id": None}, {"id": ""}, {"id": True}, {"id": [1]}])
def test_external_id_raises_when_there_is_no_usable_id(payload: dict) -> None:
    with pytest.raises(ValueError, match="no usable id"):
        source.external_id(raw_job("greenhouse", payload))


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/\x1b]8;;https://other.example\x07click\x1b[2J",  # terminal escapes
        "https://evil.example/a b",  # a space
        "https://evil.example/‮gnp.exe",  # right-to-left override
        "https://example.com/" + "a" * 2100,  # too long
    ],
)
def test_listing_url_with_control_characters_or_too_long_is_rejected(url: str) -> None:
    with pytest.raises(ValidationError, match="too long or has control characters"):
        source.normalize(raw_job("greenhouse", {**JOB, "absolute_url": url}))


def test_invisible_unicode_is_removed_from_text() -> None:
    title = "Data​ Engineer‮⁦"
    assert source.normalize(raw_job("greenhouse", {**JOB, "title": title})).title == "Data Engineer"


def test_long_text_is_cut_to_size() -> None:
    payload = {**JOB, "title": "T" * 1000, "content": "d" * 60_000}
    job = source.normalize(raw_job("greenhouse", payload))
    assert len(job.title) == 500
    assert len(job.description) == 50_000


def test_an_overlong_id_is_rejected_not_cut() -> None:
    # Cut ids could collide, so the job is skipped instead.
    with pytest.raises(ValueError, match="no usable id"):
        source.external_id(raw_job("greenhouse", {**JOB, "id": "9" * 300}))


@pytest.mark.parametrize("salary", [10**20, -5, 10_000_001])
def test_nonsense_salaries_are_dropped_but_the_job_is_kept(salary: int) -> None:
    lever = LeverSource(http=None, board="acme", company="Acme")  # type: ignore[arg-type]
    payload = {
        **LEVER_JOB,
        "salaryRange": {"currency": "USD", "interval": "per-year-salary", "min": salary, "max": 1},
    }
    job = lever.normalize(raw_job("lever", payload))
    assert job.salary_min is None
    assert job.salary_max == 1

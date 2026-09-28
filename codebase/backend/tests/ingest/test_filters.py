"""The keyword and search-default filters, as a table of cases."""

from datetime import UTC, datetime, timedelta

import pytest

from app.config import SearchDefaults
from app.ingest.filters import contains_phrase, reject_reason
from app.sources.base import Job

NOW = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)


def make_job(
    title: str = "Senior Data Engineer",
    location: str | None = "New York, NY",
    remote: bool | None = None,
    posted_days_ago: int | None = 3,
) -> Job:
    return Job(
        source="greenhouse",
        external_id="1",
        url="https://example.com/jobs/1",
        title=title,
        company="Acme",
        location=location,
        remote=remote,
        employment_type=None,
        salary_min=None,
        salary_max=None,
        salary_currency=None,
        description="",
        posted_at=None if posted_days_ago is None else NOW - timedelta(days=posted_days_ago),
    )


@pytest.mark.parametrize(
    ("text", "phrase", "expected"),
    [
        ("Senior Data Engineer", "data engineer", True),
        ("Data Engineering Manager", "data engineer", False),  # whole words only
        ("Go Developer", "go", True),
        ("Google Ads Specialist", "go", False),
        ("C++ Engineer", "c++", True),
        ("C Engineer", "c++", False),
        ("Backend (Python) Engineer", "python", True),
    ],
)
def test_contains_phrase(text: str, phrase: str, expected: bool) -> None:
    assert contains_phrase(text, phrase) is expected


CASES = [
    # (description, job, search, expected reason)
    ("matches", make_job(), SearchDefaults(), None),
    (
        "keyword missing",
        make_job(title="Product Manager"),
        SearchDefaults(),
        "keyword not in title",
    ),
    (
        "excluded word",
        make_job(title="Staff Data Engineer"),
        SearchDefaults(exclude_keywords=["staff"]),
        "excluded word: staff",
    ),
    ("too old", make_job(posted_days_ago=31), SearchDefaults(max_age_days=30), "too old"),
    ("exactly at the limit", make_job(posted_days_ago=30), SearchDefaults(max_age_days=30), None),
    ("no date is kept", make_job(posted_days_ago=None), SearchDefaults(max_age_days=1), None),
    ("no age limit", make_job(posted_days_ago=999), SearchDefaults(max_age_days=None), None),
    # locations + remote: include
    ("location match", make_job(), SearchDefaults(locations=["new york"]), None),
    (
        "location miss",
        make_job(location="Austin, TX"),
        SearchDefaults(locations=["New York"]),
        "location/remote",
    ),
    (
        "remote passes include without a location match",
        make_job(location="Remote - US", remote=True),
        SearchDefaults(locations=["New York"]),
        None,
    ),
    ("no locations = anywhere", make_job(location=None), SearchDefaults(), None),
    (
        "short location matches whole words only",
        make_job(location="Austin, TX"),
        SearchDefaults(locations=["US"]),
        "location/remote",
    ),
    (
        "short location as a word",
        make_job(location="Seattle, WA, US"),
        SearchDefaults(locations=["US"]),
        None,
    ),
    # remote: only
    (
        "only: remote job",
        make_job(remote=True),
        SearchDefaults(remote="only"),
        None,
    ),
    (
        "only: unknown is not remote",
        make_job(remote=None),
        SearchDefaults(remote="only"),
        "location/remote",
    ),
    # remote: exclude
    (
        "exclude: remote job dropped",
        make_job(remote=True),
        SearchDefaults(remote="exclude"),
        "location/remote",
    ),
    (
        "exclude: office job in a location kept",
        make_job(remote=False),
        SearchDefaults(remote="exclude", locations=["New York"]),
        None,
    ),
    (
        "exclude: still needs a location match",
        make_job(location="Austin, TX", remote=False),
        SearchDefaults(remote="exclude", locations=["New York"]),
        "location/remote",
    ),
]


@pytest.mark.parametrize(
    ("job", "search", "expected"),
    [case[1:] for case in CASES],
    ids=[case[0] for case in CASES],
)
def test_reject_reason(job: Job, search: SearchDefaults, expected: str | None) -> None:
    assert reject_reason(job, "data engineer", search, NOW) == expected

"""The keyword and search-default filters, as a table of cases."""

from datetime import UTC, datetime, timedelta

import pytest

from app.config import SearchDefaults
from app.ingest.filters import expand_keywords, reject_reason
from app.sources.base import Listing
from app.sources.text import contains_phrase

NOW = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)


def make_job(
    title: str = "Senior Data Engineer",
    location: str | None = "New York, NY",
    remote: bool | None = None,
    posted_days_ago: int | None = 3,
    employment_type: str | None = None,
) -> Listing:
    return Listing(
        source="greenhouse",
        board="acme",
        external_id="1",
        url="https://example.com/jobs/1",
        title=title,
        company="Acme",
        location=location,
        remote=remote,
        employment_type=employment_type,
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
    # job types
    ("any type by default", make_job(employment_type="internship"), SearchDefaults(), None),
    (
        "internship filtered out",
        make_job(employment_type="internship"),
        SearchDefaults(job_types=["full-time"]),
        "job type",
    ),
    (
        "undecided counts as full-time",
        make_job(employment_type=None),
        SearchDefaults(job_types=["full-time"]),
        None,
    ),
    (
        "undecided is not an internship",
        make_job(employment_type=None),
        SearchDefaults(job_types=["internship"]),
        "job type",
    ),
    (
        "several types allowed",
        make_job(employment_type="contract"),
        SearchDefaults(job_types=["full-time", "contract"]),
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
def test_reject_reason(job: Listing, search: SearchDefaults, expected: str | None) -> None:
    assert reject_reason(job, ["data engineer"], search, NOW) == expected


def test_any_keyword_can_match() -> None:
    job = make_job(title="Software Developer II")
    assert (
        reject_reason(job, ["software engineer", "software developer"], SearchDefaults(), NOW)
        is None
    )
    assert (
        reject_reason(job, ["software engineer"], SearchDefaults(), NOW) == "keyword not in title"
    )


GROUPS = [
    ["software engineer", "software developer", "SDE"],
    ["backend engineer", "backend developer"],
    ["SDE", "software development engineer"],  # overlaps the first group through "SDE"
]


def test_expansion_adds_the_whole_group() -> None:
    assert expand_keywords(["software engineer"], GROUPS) == [
        "software engineer",
        "software developer",
        "SDE",
    ]


def test_expansion_is_case_insensitive_and_keeps_your_spelling() -> None:
    assert expand_keywords(["Software Developer"], GROUPS) == [
        "Software Developer",
        "software engineer",
        "SDE",
    ]


def test_expansion_is_one_step_only() -> None:
    # "SDE" is reached through group 1, but its other group (3) isn't pulled in.
    assert "software development engineer" not in expand_keywords(["software engineer"], GROUPS)


def test_several_keywords_expand_without_repeats() -> None:
    assert expand_keywords(["backend engineer", "software developer"], GROUPS) == [
        "backend engineer",
        "backend developer",
        "software developer",
        "software engineer",
        "SDE",
    ]


def test_keyword_in_no_group_is_kept_as_is() -> None:
    assert expand_keywords(["rust"], GROUPS) == ["rust"]
    assert expand_keywords(["rust"], []) == ["rust"]

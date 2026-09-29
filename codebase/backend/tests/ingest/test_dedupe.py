"""The canonical key: the same job across boards gets one key; different jobs never share one."""

import pytest

from app.ingest.dedupe import canonical_key, normalize_company, normalize_location, normalize_title


@pytest.mark.parametrize(
    ("company", "expected"),
    [
        ("Stripe", "stripe"),
        ("Stripe, Inc.", "stripe"),
        ("STRIPE INC", "stripe"),
        ("Acme Holdings Co., Ltd.", "acme holdings"),
        ("Johnson & Johnson", "johnson and johnson"),
        ("Scale AI", "scale ai"),
        ("Anthropic PBC", "anthropic"),
        ("Inc", "inc"),  # never empties a name
        ("Datadog Labs", "datadog labs"),  # "labs" isn't a legal suffix
    ],
)
def test_normalize_company(company: str, expected: str) -> None:
    assert normalize_company(company) == expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Sr. Software Engineer", "senior software engineer"),
        ("Senior Software Engineer", "senior software engineer"),
        ("  Software   Engineer, Backend ", "software engineer backend"),
        ("Jr Data Analyst", "junior data analyst"),
        ("C++ Engineer", "c++ engineer"),
        ("C# Developer", "c# developer"),
        ("Engineer II", "engineer ii"),
    ],
)
def test_normalize_title(title: str, expected: str) -> None:
    assert normalize_title(title) == expected


def test_level_markers_keep_jobs_apart() -> None:
    assert normalize_title("Engineer II") != normalize_title("Engineer III")
    assert normalize_title("Staff Engineer") != normalize_title("Engineer")


@pytest.mark.parametrize(
    "location", ["Remote (US)", "US Remote", "Remote - US", "remote, us", "US  REMOTE"]
)
def test_remote_variants_match(location: str) -> None:
    assert normalize_location(location) == "remote us"


def test_location_order_does_not_matter() -> None:
    assert normalize_location("London / Stockholm") == normalize_location("Stockholm / London")


def test_fully_remote_and_anywhere_mean_remote() -> None:
    assert normalize_location("Fully Remote") == normalize_location("Anywhere") == "remote"


def test_no_location() -> None:
    assert normalize_location(None) == normalize_location("") == ""


def test_country_names_are_not_guessed() -> None:
    # A missed merge is the safe way to fail, so "US" and "USA" stay different.
    assert normalize_location("Remote (US)") != normalize_location("Remote (USA)")


def test_same_job_on_two_boards_has_one_key() -> None:
    greenhouse = canonical_key("Stripe", "Sr. Software Engineer", "Remote (US) / London")
    lever = canonical_key("Stripe, Inc.", "Senior Software Engineer", "London / US Remote")
    assert greenhouse == lever == "stripe|senior software engineer|london|remote us"


def test_different_jobs_have_different_keys() -> None:
    key = canonical_key("Stripe", "Software Engineer", "London")
    assert key != canonical_key("Stripe", "Software Engineer", "Dublin")
    assert key != canonical_key("Stripe", "Data Engineer", "London")
    assert key != canonical_key("Ramp", "Software Engineer", "London")

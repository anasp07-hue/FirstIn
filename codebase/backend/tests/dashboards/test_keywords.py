"""The comma-separated keywords box."""

import pytest

from app.dashboards.keywords import parse_keywords


def test_splits_trims_and_drops_blanks_and_repeats() -> None:
    text = "data engineer, Analytics Engineer, , DATA ENGINEER,  analytics   engineer "
    assert parse_keywords(text) == ["data engineer", "Analytics Engineer"]


def test_a_single_keyword() -> None:
    assert parse_keywords("  software engineer ") == ["software engineer"]


@pytest.mark.parametrize("text", ["", "   ", ", ,", ","])
def test_nothing_left_is_an_error(text: str) -> None:
    with pytest.raises(ValueError, match="at least one keyword"):
        parse_keywords(text)

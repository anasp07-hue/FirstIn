"""Loose location matching for cross-source merges (app/ingest/places.py, ADR 0033)."""

import pytest

from app.ingest.places import compatible, location_words


def test_state_names_become_codes_and_country_and_mode_words_go() -> None:
    assert location_words("Los Angeles, California, US") == {"los", "angeles", "ca", "us"}
    assert location_words("Hybrid - San Francisco, CA") == {"san", "francisco", "ca", "us"}
    assert location_words("West Virginia") == {"wv", "us"}  # not "west" + "va"
    assert location_words("United States") == {"us"}
    assert location_words("Portland, Indiana") == {"portland", "in"}  # not a mode word
    assert location_words(None) == set()


@pytest.mark.parametrize(
    ("a", "b"),
    [
        # Pairs seen live in one database (2026-12-05): a company board and a search API.
        ("New York", "New York, NY, US"),
        ("Los Angeles, CA", "Los Angeles, California, US"),
        ("San Luis Obispo, CA, US", "San Luis Obispo, California, US"),
        ("Hybrid - San Francisco, CA", "US"),
        ("United States", "US"),
        ("Remote - US", "United States"),
        ("Pittsburgh, PA", "USA"),
    ],
)
def test_the_same_place_written_differently_is_compatible(a: str, b: str) -> None:
    assert compatible(a, b) and compatible(b, a)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Seattle, WA", "San Francisco, CA"),
        ("Toronto, Canada", "US"),  # a US search result isn't a Canadian job
        ("London, UK", "United States"),
        ("Remote", "San Francisco, CA"),
        ("Portland, OR", "Portland, ME"),
        ("Portland, Indiana", "Portland, OR"),
        ("Remote (US)", "Remote - Canada"),
        ("US", "Remote - Europe"),
        (None, "Toronto, Canada"),
    ],
)
def test_different_places_are_not(a: str, b: str) -> None:
    assert not compatible(a, b) and not compatible(b, a)

from app.sources.text import html_to_text, join_locations, mentions_remote


def test_paragraphs_and_lists_become_lines() -> None:
    markup = "<h2>About</h2><p>We build   things.</p><ul><li>Python</li><li>SQL</li></ul>"
    assert html_to_text(markup) == "About\n\nWe build things.\n\n- Python\n\n- SQL"


def test_entities_are_decoded() -> None:
    assert html_to_text("<p>R&amp;D &mdash; caf&eacute;</p>") == "R&D — café"


def test_escaped_html_is_unescaped_first() -> None:
    # Greenhouse sends its HTML as entities.
    assert html_to_text("&lt;p&gt;Hello &amp;amp; welcome&lt;/p&gt;", escaped=True) == (
        "Hello & welcome"
    )


def test_scripts_and_styles_are_dropped() -> None:
    markup = "<style>p{color:red}</style><p>Text</p><script>alert(1)</script>"
    assert html_to_text(markup) == "Text"


def test_non_breaking_spaces_become_spaces() -> None:
    assert html_to_text("<p>a&nbsp;b</p>") == "a b"


def test_empty_or_missing_input() -> None:
    assert html_to_text(None) == ""
    assert html_to_text("") == ""


def test_plain_text_passes_through() -> None:
    assert html_to_text("no markup here") == "no markup here"


def test_mentions_remote_matches_the_whole_word() -> None:
    assert mentions_remote("San Francisco Bay Area or Remote (U.S.)")
    assert mentions_remote(None, "London", "REMOTE")
    assert not mentions_remote("Remotely Park, CA")  # hypothetical town, not "remote"
    assert not mentions_remote(None, "")


def test_join_locations_trims_and_drops_repeats() -> None:
    assert join_locations("London ", "Stockholm", "London") == "London / Stockholm"
    assert join_locations(None, "  ") is None


def test_title_keywords_match_their_plural_too() -> None:
    from app.sources.text import excluded_word, has_keyword

    assert has_keyword("Software Engineers, SRE", ["software engineer"])
    assert has_keyword("C++ Developer", ["c++"])
    assert not has_keyword("Engineering Manager", ["engineer"])  # still whole words
    assert not has_keyword("C++s", ["c++"])  # no plural after a symbol
    assert excluded_word("Seniors Program Lead", ["senior"]) == "senior"


def test_places_do_not_match_a_plural() -> None:
    from app.sources.text import contains_phrase

    assert not contains_phrase("Las Vegas, NV", "LA")
    assert contains_phrase("LA / SF", "LA")


def test_short_keywords_get_no_plural() -> None:
    from app.sources.text import excluded_word, has_keyword

    assert not has_keyword("SAS Programmer", ["SA"])
    assert excluded_word("SRS Analyst", ["sr"]) is None
    assert has_keyword("Senior Devs", ["dev"])

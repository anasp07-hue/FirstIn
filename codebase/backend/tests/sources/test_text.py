from app.sources.text import html_to_text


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

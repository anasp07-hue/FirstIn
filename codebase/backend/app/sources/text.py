"""Text helpers shared by adapters: HTML to plain text, phrase match, remote detection, locations.

Scoring and keyword filters need words, not markup. Block tags become line breaks so bullet
lists stay readable; everything else is dropped. This is *not* sanitizing HTML for display —
the dashboard will do that separately when it shows descriptions.
"""

import html
import re
from html.parser import HTMLParser

BLOCK_TAGS = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr"}
SKIP_TAGS = {"script", "style"}


class _TextCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)  # turns &amp; etc. into characters
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in SKIP_TAGS:
            self._skip_depth += 1
        elif tag in BLOCK_TAGS:
            self.parts.append("\n")
            if tag == "li":
                self.parts.append("- ")

    def handle_endtag(self, tag: str) -> None:
        if tag in SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.parts.append(data)


def html_to_text(markup: str | None, *, escaped: bool = False) -> str:
    """Plain text from HTML. `escaped=True` for HTML sent as entities (`&lt;p&gt;`), as
    Greenhouse does."""
    if not markup:
        return ""
    if escaped:
        markup = html.unescape(markup)
    collector = _TextCollector()
    collector.feed(markup)
    collector.close()
    text = "".join(collector.parts).replace("\xa0", " ")
    lines = (re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines())
    # Keep single blank lines between blocks, drop runs of them.
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def contains_phrase(text: str, phrase: str, *, plural: bool = False) -> bool:
    """Case-insensitive whole-word match: "go" doesn't match "Google". With `plural`, a trailing
    "s" is allowed too, so "software engineer" matches "Software Engineers" (for titles; not for
    places, where "LA" would match "Las Vegas"). Only "s": "Technology" doesn't match
    "Technologies".

    Lookarounds instead of \\b so keywords ending in symbols ("C++", "C#") still work.
    """
    phrase = phrase.strip()
    last_word = re.split(r"\W", phrase)[-1]
    # Not after a symbol ("C++") or a short word ("SA" would match "SAS", "Sr" "SRS").
    suffix = "s?" if plural and len(last_word) >= 3 and last_word.isalpha() else ""
    pattern = rf"(?<!\w){re.escape(phrase)}{suffix}(?!\w)"
    return re.search(pattern, text, re.IGNORECASE) is not None


def has_keyword(title: str, keywords: list[str]) -> bool:
    """True if the title has any of the search keywords, or their plural (the first filter)."""
    return any(contains_phrase(title, keyword, plural=True) for keyword in keywords)


def excluded_word(title: str, words: list[str]) -> str | None:
    """The first of `words` (or its plural) in the title, if any (search.exclude_keywords)."""
    return next((word for word in words if contains_phrase(title, word, plural=True)), None)


REMOTE_WORD = re.compile(r"\bremote\b", re.IGNORECASE)


def mentions_remote(*texts: str | None) -> bool:
    """True if any text says "remote", e.g. a location like "SF Bay Area or Remote (U.S.)"."""
    return any(text and REMOTE_WORD.search(text) for text in texts)


def join_locations(*names: str | None) -> str | None:
    """Locations as one string, trimmed and without repeats, e.g. "London / Stockholm"."""
    unique = dict.fromkeys(name.strip() for name in names if name and name.strip())
    return " / ".join(unique) or None

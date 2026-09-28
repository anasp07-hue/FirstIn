"""Text helpers shared by adapters: HTML to plain text, remote detection, location lists.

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


REMOTE_WORD = re.compile(r"\bremote\b", re.IGNORECASE)


def mentions_remote(*texts: str | None) -> bool:
    """True if any text says "remote", e.g. a location like "SF Bay Area or Remote (U.S.)"."""
    return any(text and REMOTE_WORD.search(text) for text in texts)


def join_locations(*names: str | None) -> str | None:
    """Locations as one string, trimmed and without repeats, e.g. "London / Stockholm"."""
    unique = dict.fromkeys(name.strip() for name in names if name and name.strip())
    return " / ".join(unique) or None

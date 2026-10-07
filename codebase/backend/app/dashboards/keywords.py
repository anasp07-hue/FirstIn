"""The comma-separated keywords box and the "Include similar listings" toggle (spec FR-5a)."""

import argparse


def parse_keywords(text: str) -> list[str]:
    """Split on commas, trim, and drop blanks and repeats (ignoring case, first spelling kept).

    "data engineer, Analytics Engineer, , DATA ENGINEER" -> ["data engineer", "Analytics Engineer"]
    Raises ValueError when nothing is left.
    """
    return clean_keywords(text.split(","))


def clean_keywords(parts: list[str]) -> list[str]:
    """Trim each keyword and drop blanks and repeats, without splitting on commas again (the API
    receives a list, so "Software Engineer, Backend" stays one keyword). Raises ValueError when
    nothing is left."""
    keywords: dict[str, str] = {}  # lowercased -> as written; a dict keeps insertion order
    for part in parts:
        keyword = " ".join(part.split())  # also collapses runs of spaces inside a keyword
        if keyword:
            keywords.setdefault(keyword.casefold(), keyword)
    if not keywords:
        raise ValueError('enter at least one keyword, e.g. "data engineer, analytics engineer"')
    return list(keywords.values())


def add_similar_flags(parser: argparse.ArgumentParser) -> None:
    """--include-similar (the default) or --exact; shared with app.ingest's dry run."""
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--include-similar",
        dest="include_similar",
        action="store_true",
        default=True,
        help="also match similar titles: keyword groups, plus LLM suggestions on refresh (default)",
    )
    group.add_argument(
        "--exact",
        dest="include_similar",
        action="store_false",
        help="match only the keywords as typed",
    )

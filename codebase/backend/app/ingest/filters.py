"""Decide whether a normalized job matches the search: keyword plus the search defaults (FR-5).

Company boards have no search API, so we download everything and filter here. These are pure
functions of the job, so every source (including later search APIs) shares one set of rules,
and they're tested without any network.
"""

import re
from datetime import datetime, timedelta

from app.config import SearchDefaults
from app.sources.base import Job


def contains_phrase(text: str, phrase: str) -> bool:
    """Case-insensitive whole-word match: "go" doesn't match "Google".

    Lookarounds instead of \\b so keywords ending in symbols ("C++", "C#") still work.
    """
    pattern = rf"(?<!\w){re.escape(phrase.strip())}(?!\w)"
    return re.search(pattern, text, re.IGNORECASE) is not None


def reject_reason(job: Job, keyword: str, search: SearchDefaults, now: datetime) -> str | None:
    """None if the job matches; otherwise a short reason, used to explain what was dropped."""
    # Title only: matching descriptions floods results ("you'll work with data engineers").
    # Judging relevance from the description is the match score's job (a later stage).
    if not contains_phrase(job.title, keyword):
        return "keyword not in title"

    for word in search.exclude_keywords:
        if contains_phrase(job.title, word):
            return f"excluded word: {word}"

    if not _location_ok(job, search):
        return "location/remote"

    if search.max_age_days is not None and job.posted_at is not None:
        if now - job.posted_at > timedelta(days=search.max_age_days):
            return "too old"

    return None


def _location_ok(job: Job, search: SearchDefaults) -> bool:
    # Whole words, so "US" matches "Remote (US)" but not "Austin" or "Brussels".
    in_a_location = not search.locations or any(
        contains_phrase(job.location or "", place) for place in search.locations
    )
    if search.remote == "only":
        return job.remote is True
    if search.remote == "exclude":
        return job.remote is not True and in_a_location
    return in_a_location or job.remote is True  # "include"

"""Decide whether a normalized job matches the search: keywords plus the search defaults (FR-5).

Company boards have no search API, so we download everything and filter here. These are pure
functions of the job, so every source (including later search APIs) shares one set of rules,
and they're tested without any network.
"""

from datetime import datetime, timedelta

from app.config import SearchDefaults
from app.sources.base import Listing
from app.sources.text import contains_phrase, excluded_word, has_keyword

JOB_TYPE_REASON = "job type"


def expand_keywords(keywords: list[str], groups: list[list[str]]) -> list[str]:
    """The keywords plus every term grouped with them, without repeats, in a stable order.

    This is query expansion: "software engineer" also searches "software developer" when a
    group lists both. It's one step only; a term found through a group doesn't pull in
    other groups it's in, so groups can't chain into unrelated titles.
    """
    expanded: dict[str, str] = {}  # lowercased -> as written; a dict keeps insertion order
    for keyword in keywords:
        expanded.setdefault(keyword.strip().lower(), keyword.strip())
        for group in groups:
            if any(term.strip().lower() == keyword.strip().lower() for term in group):
                for term in group:
                    expanded.setdefault(term.strip().lower(), term.strip())
    return list(expanded.values())


def add_terms(keywords: list[str], terms: list[str]) -> list[str]:
    """`keywords` plus any of `terms` not already there (ignoring case), in order."""
    result = list(keywords)
    seen = {keyword.casefold() for keyword in keywords}
    for term in terms:
        if term.casefold() not in seen:
            seen.add(term.casefold())
            result.append(term)
    return result


def reject_reason(
    job: Listing, keywords: list[str], search: SearchDefaults, now: datetime
) -> str | None:
    """None if the job matches; otherwise a short reason, used to explain what was dropped."""
    # Title only: matching descriptions floods results ("you'll work with data engineers").
    # Judging relevance from the description is the match score's job (a later stage).
    # The two title checks are shared with SmartRecruiters, which runs them before fetching a
    # job in full (ADR 0025); sharing them means it can never skip a job these would keep.
    if not has_keyword(job.title, keywords):
        return "keyword not in title"
    if word := excluded_word(job.title, search.exclude_keywords):
        return f"excluded word: {word}"

    if not _location_ok(job, search):
        return "location/remote"

    if search.max_age_days is not None and job.posted_at is not None:
        if now - job.posted_at > timedelta(days=search.max_age_days):
            return "too old"

    # Checked last, so "job type" means every other filter passed: a job the rules couldn't
    # classify is worth asking the LLM about only then (app/ingest/run.py). Jobs still
    # undecided count as full-time, because a job that says nothing almost always is.
    if search.job_types and (job.employment_type or "full-time") not in search.job_types:
        return JOB_TYPE_REASON

    return None


def _location_ok(job: Listing, search: SearchDefaults) -> bool:
    # Whole words, so "US" matches "Remote (US)" but not "Austin" or "Brussels".
    in_a_location = not search.locations or any(
        contains_phrase(job.location or "", place) for place in search.locations
    )
    if search.remote == "only":
        return job.remote is True
    if search.remote == "exclude":
        return job.remote is not True and in_a_location
    return in_a_location or job.remote is True  # "include"

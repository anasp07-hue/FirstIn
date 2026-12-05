"""Loose location matching for cross-source merges (ADR 0033).

Sources write the same place differently: "New York" (a company board), "New York, NY, US"
(Jooble), "Los Angeles, California, US" (Adzuna), "US" or "United States" (a search API that
only knows the country). The canonical key (app/ingest/dedupe.py) keeps those apart on purpose:
it's exact and stored. This module is the looser second look, used only when the key finds
nothing: two locations are *compatible* when one's words fit inside the other's, after US state
names become their codes and the country and work-mode words are dropped.
"""

import re

from app.ingest.dedupe import _words

US_STATES = {
    "alabama": "al",
    "alaska": "ak",
    "arizona": "az",
    "arkansas": "ar",
    "california": "ca",
    "colorado": "co",
    "connecticut": "ct",
    "delaware": "de",
    "district of columbia": "dc",
    "florida": "fl",
    "georgia": "ga",
    "hawaii": "hi",
    "idaho": "id",
    "illinois": "il",
    "indiana": "in",
    "iowa": "ia",
    "kansas": "ks",
    "kentucky": "ky",
    "louisiana": "la",
    "maine": "me",
    "maryland": "md",
    "massachusetts": "ma",
    "michigan": "mi",
    "minnesota": "mn",
    "mississippi": "ms",
    "missouri": "mo",
    "montana": "mt",
    "nebraska": "ne",
    "nevada": "nv",
    "new hampshire": "nh",
    "new jersey": "nj",
    "new mexico": "nm",
    "new york": "ny",
    "north carolina": "nc",
    "north dakota": "nd",
    "ohio": "oh",
    "oklahoma": "ok",
    "oregon": "or",
    "pennsylvania": "pa",
    "rhode island": "ri",
    "south carolina": "sc",
    "south dakota": "sd",
    "tennessee": "tn",
    "texas": "tx",
    "utah": "ut",
    "vermont": "vt",
    "virginia": "va",
    "washington": "wa",
    "west virginia": "wv",
    "wisconsin": "wi",
    "wyoming": "wy",
}
# Codes that are also English words ("or", "me"): not proof of a US place on their own.
AMBIGUOUS_CODES = {"in", "or", "me", "hi", "ok", "de", "id", "oh"}
US_CODES = set(US_STATES.values()) - AMBIGUOUS_CODES
# Longest first, so "west virginia" becomes "wv" before "virginia" could become "va".
_STATE_NAMES = re.compile(r"\b(" + "|".join(sorted(US_STATES, key=len, reverse=True)) + r")\b")
COUNTRY_PHRASES = re.compile(r"\b(united states of america|united states|usa|us|america)\b")
US = "us"  # the one word every way of writing the country becomes
# How the job is worked, not where: dropped so "Hybrid - San Francisco, CA" matches "San Francisco".
# Dropped before state names become codes, so "Indiana" ("in") isn't mistaken for "in".
MODE_WORDS = {"hybrid", "onsite", "on", "site", "in", "office", "based"}


def location_words(location: str | None) -> frozenset[str]:
    """The words that say where a job is: state names as codes, the country as "us", and no
    work-mode words. A US state code implies "us". So "Los Angeles, California, US" and
    "Los Angeles, CA" both give {"los", "angeles", "ca", "us"}, and "US" gives {"us"}."""
    text = " ".join(word for word in _words(location or "") if word not in MODE_WORDS)
    text = _STATE_NAMES.sub(lambda match: US_STATES[match.group(1)], text)
    words = set(COUNTRY_PHRASES.sub(f" {US} ", text).split())
    if words & US_CODES:
        words.add(US)
    return frozenset(words)


def compatible(a: str | None, b: str | None) -> bool:
    """Could these two locations be the same job's? One's words must fit inside the other's.
    "US" fits any place that says or implies the US, but not "Toronto, Canada", and
    "Remote (US)" doesn't fit "Remote - Canada". An unstated location fits only a US or remote
    one: it says nothing, so it shouldn't join a job abroad."""
    wa, wb = location_words(a), location_words(b)
    if not wa or not wb:
        other = wa or wb
        return not other or bool(other & {US, "remote"})
    return wa <= wb or wb <= wa

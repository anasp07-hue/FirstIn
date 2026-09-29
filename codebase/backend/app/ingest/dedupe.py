"""The canonical key that spots the same real job listed on different boards (spec FR-6).

    canonical_key("Stripe, Inc.", "Sr. Software Engineer", "Remote (US) / London")
        -> "stripe|senior software engineer|london|remote us"

The rules are deliberately conservative. A *missed* merge shows the same job twice, which is
visible and harmless. A *false* merge hides a real job and makes two jobs share one status and
one set of notes. So only differences that clearly don't change the job are removed: case,
punctuation, spacing, legal suffixes, "Sr"/"Jr", and the order of words and locations.
Level markers ("II", "III", "Staff") are kept, because "Engineer II" and "Engineer III" are
different jobs. See ADR 0008.

The key is computed once, when a job is first stored, and never changed afterwards.
"""

import re
import unicodedata

# Removed from the end of a company name, repeatedly ("Acme Holdings Co., Ltd." keeps
# "holdings"). Kept short on purpose: dropping words like "labs" or "technologies" would start
# merging different companies.
LEGAL_SUFFIXES = {
    "inc",
    "incorporated",
    "llc",
    "ltd",
    "limited",
    "corp",
    "corporation",
    "co",
    "plc",
    "gmbh",
    "pbc",
}
TITLE_WORDS = {"sr": "senior", "jr": "junior"}
REMOTE_PHRASES = {"fully remote": "remote", "anywhere": "remote", "remote anywhere": "remote"}
LOCATION_SEPARATORS = re.compile(r"[/;|]")
# Anything that isn't a letter, digit, "+" or "#" becomes a space, so "C++" and "C#" survive.
NOT_A_WORD_CHAR = re.compile(r"[^\w+#]|_")


def _words(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text).casefold().replace("&", " and ")
    return NOT_A_WORD_CHAR.sub(" ", text).split()


def normalize_company(company: str) -> str:
    words = _words(company)
    while len(words) > 1 and words[-1] in LEGAL_SUFFIXES:
        words.pop()
    return " ".join(words)


def normalize_title(title: str) -> str:
    return " ".join(TITLE_WORDS.get(word, word) for word in _words(title))


def normalize_location(location: str | None) -> str:
    """Each location's words sorted, then the locations sorted, without repeats.

    Sorting the words makes "Remote (US)", "US Remote" and "Remote - US" the same; sorting the
    locations makes "London / Stockholm" equal "Stockholm / London".
    """
    if not location:
        return ""
    places: set[str] = set()
    for part in LOCATION_SEPARATORS.split(location):
        joined = " ".join(_words(part))
        joined = REMOTE_PHRASES.get(joined, joined)
        if joined:
            places.add(" ".join(sorted(joined.split())))
    return "|".join(sorted(places))


def canonical_key(company: str, title: str, location: str | None) -> str:
    return f"{normalize_company(company)}|{normalize_title(title)}|{normalize_location(location)}"

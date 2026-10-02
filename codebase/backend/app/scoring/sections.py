"""Split a job description into requirement tiers (required / nice to have).

Descriptions are loosely structured: headings like "Requirements:" or "Nice to have", bullet lists
under them. We detect headings, tag each section, and tag individual lines that say "preferred" or
"a plus" even inside a required section.
"""

import re
from dataclasses import dataclass

NICE_HEADING = re.compile(
    r"nice[- ]to[- ]have|preferred|bonus|extra credit|good to have|desired|a plus|"
    r"what would (?:make|set) you|ideal(?:ly)?",
    re.IGNORECASE,
)
IGNORE_HEADING = re.compile(
    r"benefit|perk|compensation|salary|pay\b|about us|about the company|who we are|"
    r"equal opportunity|eeo|our (?:culture|values|mission|team)|why (?:join|us)|how to apply|"
    r"what we offer|diversity|privacy|legal|about (?!you\b)\w+$",
    re.IGNORECASE,
)
REQUIRED_HEADING = re.compile(
    r"requirement|qualification|must[- ]have|what you(?:'|’)?ll need|what you need|"
    r"what we(?:'|’)?re looking for|you have|you bring|what you bring|who you are|about you|"
    r"minimum|basic|your background|you should have|skills|experience|you(?:'|’)?ll bring|"
    r"you will bring|looking for",
    re.IGNORECASE,
)
NEUTRAL_HEADING = re.compile(
    r"responsibilit|what you(?:'|’)?ll do|what you will do|the role|the job|the position|"
    r"duties|day[- ]to[- ]day|overview|description|about the (?:job|role|position)|your role|"
    r"in this role|summary",
    re.IGNORECASE,
)
NICE_LINE = re.compile(
    r"nice[- ]to[- ]have|\bpreferred\b|\bbonus\b|\ba plus\b|\bis a plus\b|\bideally\b|"
    r"\bdesirable\b|\bfamiliarity with\b|\bexposure to\b|\bwould be (?:great|nice|a plus)\b",
    re.IGNORECASE,
)
MAX_HEADING_WORDS = 9
SHORT_HEADING_WORDS = 3  # longest heading accepted without a colon or markup
PREPOSITION = re.compile(r"\b(?:with|in|using|of|for|on)\b", re.IGNORECASE)
MAX_HEADING_CHARS = 70


@dataclass
class Segment:
    text: str
    tier: str  # "required" | "nice" | "ignore"


def _heading_kind(line: str) -> str | None:
    text = line.strip()
    if text.startswith(("-", "•")) or re.match(r"\*(?!\*)\s", text):
        return None  # a bullet (a "**" is bold markup, not a bullet)
    stripped = text.strip("*#_ ").rstrip(":").strip("*#_ ").strip()
    if not stripped:
        return None
    if len(stripped) > MAX_HEADING_CHARS or len(stripped.split()) > MAX_HEADING_WORDS:
        return None
    marked = text.endswith(":") or text.startswith(("#", "**", "__")) or text.endswith(("**", "__"))
    if not marked and (
        len(stripped.split()) > SHORT_HEADING_WORDS
        or PREPOSITION.search(stripped)
        or stripped.endswith((".", ",", ";"))
    ):
        # Without a colon or markup it must be short and not sentence-like, or a requirement
        # such as "Python experience" or "Experience with benefits" would be swallowed.
        return None
    for kind, pattern in (
        ("nice", NICE_HEADING),
        ("ignore", IGNORE_HEADING),
        ("required", REQUIRED_HEADING),
        ("neutral", NEUTRAL_HEADING),
    ):
        # An unmarked heading must start with its keyword ("Skills"), so "Strong Python skills"
        # stays a requirement.
        if (pattern.search if marked else pattern.match)(stripped):
            return kind
    return None


def split_tiers(description: str) -> list[Segment]:
    """Each non-empty line, tagged with the tier its section and wording give it.

    Lines under a responsibilities/intro section count as required when the listing has no
    requirements section of its own, and as nice-to-have when it does (the real requirements are
    listed elsewhere, so what's mentioned in passing is a bonus).
    """
    lines = [line for line in description.splitlines() if line.strip()]
    kinds: list[tuple[str, str]] = []  # (section kind, line)
    section = "neutral"
    for line in lines:
        heading = _heading_kind(line)
        if heading is not None:
            section = heading
            continue
        kinds.append((section, line))
    has_required_section = any(kind == "required" for kind, _ in kinds)

    segments: list[Segment] = []
    for kind, line in kinds:
        if kind == "ignore":
            tier = "ignore"
        elif kind == "nice" or NICE_LINE.search(line):
            tier = "nice"
        elif kind == "required":
            tier = "required"
        else:  # neutral
            tier = "nice" if has_required_section else "required"
        segments.append(Segment(line, tier))
    return segments

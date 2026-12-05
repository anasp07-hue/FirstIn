"""Ceilings on the total score, applied after the weighted average (polish list, 2026-12-05).

The weighted average can't tell "nothing blocks you" from "the listing said nothing": a 500-char
snippet has every requirement unknown (neutral) and few skills, so it scored ~86 and High. A cap
keeps the average simple and states its reason: a listing with little evidence is at most
Medium, and a job of a type you don't search for is at most Low.
"""

from dataclasses import dataclass

from app.config import ScoringConfig
from app.models import Job
from app.scoring.types import Check, Explanation


@dataclass
class Cap:
    limit: int  # the highest total allowed
    reason: str


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def caps_for(job: Job, skills: int, checks: list[Check], config: ScoringConfig) -> list[Cap]:
    """`skills`: how many known skills the listing names (required + nice-to-have)."""
    thresholds, evidence = config.priority_thresholds, config.evidence
    caps = []
    chars = len(job.description.strip())
    if skills < evidence.min_skills or chars < evidence.min_chars:
        caps.append(
            Cap(
                thresholds.high - 1,
                f"little evidence: the listing names {_plural(skills, 'known skill')} "
                f"in {_plural(chars, 'character')}, too little to rate it High",
            )
        )
    if any(check.name == "job type" and check.status == "fail" for check in checks):
        caps.append(Cap(thresholds.medium - 1, "not a job type you search for"))
    return caps


def apply_caps(total: int, caps: list[Cap]) -> int:
    return min([total, *(cap.limit for cap in caps)])


def skills_named(explanation: Explanation) -> int:
    e = explanation
    return len(e.matched_required + e.missing_required + e.matched_nice + e.missing_nice)


def ceiling(job: Job, explanation: Explanation, config: ScoringConfig) -> int | None:
    """The lowest cap for a scored job, whether or not it lowered the stored total, rebuilt from
    its stored explanation. `tune` applies it to every weight set it tries."""
    caps = caps_for(job, skills_named(explanation), explanation.checks, config)
    return min((cap.limit for cap in caps), default=None)

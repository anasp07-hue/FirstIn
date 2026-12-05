"""The shapes scoring produces. The explanation is stored as JSON next to the score (FR-11)."""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel


class Priority(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


# pass: meets it · partial: close · fail: doesn't · unknown: the listing or you didn't say
# (neutral, not counted) · n/a: the listing doesn't ask
CheckStatus = Literal["pass", "partial", "fail", "unknown", "n/a"]


class Check(BaseModel):
    """One hard-requirement check. `fit` is 0-1, or None when it can't be judged."""

    name: str  # years | degree | location | work authorization | seniority
    status: CheckStatus
    fit: float | None
    detail: str


class Explanation(BaseModel):
    summary: str
    matched_required: list[str] = []
    missing_required: list[str] = []  # gaps: shown to the user, never suggested as additions
    matched_nice: list[str] = []
    missing_nice: list[str] = []
    checks: list[Check] = []
    # Weight actually applied to each component, after leaving out the ones that were None.
    weights_used: dict[str, float] = {}
    # Why the total was lowered to a ceiling, if it was (app/scoring/caps.py), and the total
    # before that. Empty / None: not capped.
    caps: list[str] = []
    uncapped_total: int | None = None


class ScoreResult(BaseModel):
    total: int  # 0-100
    priority: Priority
    semantic: float | None  # components are 0-1; None = couldn't be computed
    keyword: float | None
    requirements: float | None
    explanation: Explanation

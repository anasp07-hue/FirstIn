"""Combine component scores into the 0-100 total and derive High/Medium/Low (FR-10, FR-13a)."""

import math

from app.config import PriorityThresholds, ScoreWeights
from app.scoring.types import Priority


def priority_for(total: int, thresholds: PriorityThresholds) -> Priority:
    if total >= thresholds.high:
        return Priority.HIGH
    if total >= thresholds.medium:
        return Priority.MEDIUM
    return Priority.LOW


def combine(
    components: dict[str, float | None], weights: ScoreWeights
) -> tuple[int, dict[str, float]]:
    """Weighted average of the components that exist, scaled to 0-100 and rounded half up.

    Returns the total and the weight each used component actually got (they sum to 1).
    A component that is None (not computed, or nothing to compare) is left out and the others
    fill its share. With none left, the total is 0.
    """
    raw = weights.model_dump()
    used = {name: raw[name] for name, value in components.items() if value is not None}
    used = {name: weight for name, weight in used.items() if weight > 0}
    scale = sum(used.values())
    if scale == 0:
        return 0, {}
    shares = {name: weight / scale for name, weight in used.items()}
    value = sum(shares[name] * (components[name] or 0.0) for name in shares)
    return math.floor(value * 100 + 0.5), shares

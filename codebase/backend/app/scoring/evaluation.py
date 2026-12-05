"""How well do the scores agree with your labels? (spec FR-13, Stage 4c)

The headline number is *concordance* (also called pairwise accuracy, a generalisation of AUC):
take every pair of labelled jobs where you rated one higher than the other (good > ok > bad) and
count how often the score agrees. 1.0 is a perfect ranking, 0.5 is a coin flip, 0.0 is backwards.
Equal scores count as half. With few labels it is a rough guide, not a precise measurement.
"""

import itertools
from dataclasses import dataclass

from app.config import PriorityThresholds, ScoreWeights
from app.scoring.labels import LABELS
from app.scoring.priority import combine, priority_for

RANK = {"bad": 0, "ok": 1, "good": 2}


@dataclass(frozen=True)
class Rated:
    """A labelled job with its stored score components (each 0-1 or None)."""

    job_id: int
    label: str
    total: int
    semantic: float | None
    keyword: float | None
    requirements: float | None
    title: str = ""
    ceiling: int | None = None  # the job's lowest score cap (app/scoring/caps.py), if any


def concordance(
    items: list[tuple[str, float]], only: tuple[str, str] | None = None
) -> float | None:
    """Share of (higher label, lower label) pairs the score orders correctly; None if no pairs.

    `only=("good", "bad")` restricts it to those two labels.
    """
    agree = pairs = 0.0
    for (label_a, score_a), (label_b, score_b) in itertools.combinations(items, 2):
        if RANK[label_a] == RANK[label_b]:
            continue
        high, low = ((label_a, score_a), (label_b, score_b))
        if RANK[label_a] < RANK[label_b]:
            high, low = low, high
        if only and (high[0], low[0]) != only:
            continue
        pairs += 1
        agree += 1 if high[1] > low[1] else 0.5 if high[1] == low[1] else 0
    return agree / pairs if pairs else None


def mean_by_label(rated: list[Rated]) -> dict[str, float]:
    return {
        label: sum(r.total for r in group) / len(group)
        for label in LABELS
        if (group := [r for r in rated if r.label == label])
    }


def priority_table(rated: list[Rated], thresholds: PriorityThresholds) -> dict[str, dict[str, int]]:
    """label -> {priority: how many}, using the totals as stored."""
    table: dict[str, dict[str, int]] = {label: {} for label in LABELS}
    for r in rated:
        key = priority_for(r.total, thresholds).value
        table[r.label][key] = table[r.label].get(key, 0) + 1
    return table


def worst_misses(rated: list[Rated], limit: int = 5) -> list[tuple[Rated, Rated]]:
    """The (better-labelled, worse-labelled) pairs the score gets most wrong, biggest gap first."""
    misses = [
        (high, low)
        for high, low in itertools.permutations(rated, 2)
        if RANK[high.label] > RANK[low.label] and high.total < low.total
    ]
    misses.sort(
        key=lambda pair: (pair[0].total - pair[1].total, -RANK[pair[0].label] + RANK[pair[1].label])
    )
    return misses[:limit]


def total_with(r: Rated, weights: ScoreWeights) -> int:
    """The total these weights would give, capped like a real score (ADR 0031)."""
    components = {"semantic": r.semantic, "keyword": r.keyword, "requirements": r.requirements}
    total = combine(components, weights)[0]
    return total if r.ceiling is None else min(total, r.ceiling)


def weight_grid(step: float = 0.1) -> list[ScoreWeights]:
    """Every weight triple in multiples of `step` that sums to 1 (ratios are all that matter)."""
    n = round(1 / step)
    return [
        ScoreWeights(
            semantic=round(a * step, 6),
            keyword=round(b * step, 6),
            requirements=round((n - a - b) * step, 6),
        )
        for a in range(n + 1)
        for b in range(n + 1 - a)
    ]


@dataclass(frozen=True)
class Trial:
    weights: ScoreWeights
    concordance: float


def try_weights(rated: list[Rated], grid: list[ScoreWeights], current: ScoreWeights) -> list[Trial]:
    """Score every weight combination; best first. Ties go to the one closest to `current`, so
    the defaults only change when something is clearly better."""

    def distance(w: ScoreWeights) -> float:
        total, now = sum(w.model_dump().values()), sum(current.model_dump().values())
        return sum(
            abs(w.model_dump()[k] / total - v / now) for k, v in current.model_dump().items()
        )

    trials = []
    for weights in grid:
        items = [(r.label, float(total_with(r, weights))) for r in rated]
        value = concordance(items)
        if value is not None:
            trials.append(Trial(weights, value))
    trials.sort(key=lambda t: (-round(t.concordance, 6), distance(t.weights)))
    return trials

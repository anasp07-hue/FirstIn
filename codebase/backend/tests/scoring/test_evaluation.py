import pytest

from app.config import PriorityThresholds, ScoreWeights
from app.scoring.evaluation import (
    Rated,
    concordance,
    mean_by_label,
    priority_table,
    try_weights,
    weight_grid,
    worst_misses,
)


def rated(job_id: int, label: str, total: int, **parts: float | None) -> Rated:
    return Rated(
        job_id, label, total, parts.get("semantic"), parts.get("keyword"), parts.get("requirements")
    )


def test_concordance_perfect_reversed_and_ties() -> None:
    assert concordance([("good", 90), ("ok", 60), ("bad", 10)]) == 1.0
    assert concordance([("good", 10), ("ok", 60), ("bad", 90)]) == 0.0
    assert concordance([("good", 50), ("bad", 50)]) == 0.5
    assert concordance([("good", 80), ("good", 20)]) is None  # no pair to compare
    assert concordance([("good", 80), ("ok", 70), ("bad", 90)], only=("good", "bad")) == 0.0


def test_summaries() -> None:
    jobs = [rated(1, "good", 80), rated(2, "bad", 30), rated(3, "bad", 60)]
    assert mean_by_label(jobs) == {"good": 80, "bad": 45}
    table = priority_table(jobs, PriorityThresholds())
    assert table["good"] == {"high": 1} and table["bad"] == {"low": 1, "medium": 1}
    assert worst_misses(jobs) == []


def test_worst_misses_lists_the_biggest_gap_first() -> None:
    jobs = [rated(1, "good", 40), rated(2, "bad", 90), rated(3, "bad", 50)]
    misses = worst_misses(jobs)
    assert [(better.job_id, worse.job_id) for better, worse in misses] == [(1, 2), (1, 3)]


def test_weight_grid_covers_the_simplex() -> None:
    grid = weight_grid()
    assert len(grid) == 66
    assert all(sum(w.model_dump().values()) == pytest.approx(1) for w in grid)


def test_tuning_finds_the_component_that_separates_the_labels() -> None:
    # Only `keyword` agrees with the labels; the other components are backwards or flat.
    jobs = [
        rated(1, "good", 0, semantic=0.1, keyword=0.9, requirements=0.5),
        rated(2, "good", 0, semantic=0.2, keyword=0.8, requirements=0.5),
        rated(3, "bad", 0, semantic=0.9, keyword=0.1, requirements=0.5),
        rated(4, "bad", 0, semantic=0.8, keyword=0.2, requirements=0.5),
    ]
    trials = try_weights(jobs, weight_grid(), ScoreWeights())
    assert trials[0].concordance == 1.0
    assert trials[0].weights.keyword > trials[0].weights.semantic


def test_tuning_prefers_the_current_weights_on_a_tie() -> None:
    jobs = [
        rated(1, "good", 0, semantic=0.9, keyword=0.9, requirements=0.9),
        rated(2, "bad", 0, semantic=0.1, keyword=0.1, requirements=0.1),
    ]
    current = ScoreWeights(semantic=0.4, keyword=0.4, requirements=0.2)
    best = try_weights(jobs, weight_grid(), current)[0]
    assert (best.weights.semantic, best.weights.keyword) == (0.4, 0.4)


def test_the_default_weights_are_on_the_grid() -> None:
    assert ScoreWeights(semantic=0.2, keyword=0.2, requirements=0.6) in weight_grid()


def test_tuning_applies_each_jobs_score_cap() -> None:
    from app.scoring.evaluation import total_with

    keyword_only = ScoreWeights(semantic=0, keyword=1, requirements=0)
    capped = Rated(1, "bad", 64, None, 1.0, None, ceiling=64)
    free = Rated(2, "good", 90, None, 0.9, None)
    assert total_with(capped, keyword_only) == 64  # 100 without the cap
    assert total_with(free, keyword_only) == 90

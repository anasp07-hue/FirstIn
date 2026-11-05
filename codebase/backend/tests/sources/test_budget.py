"""CallBudget: daily and lifetime quotas, counted per request."""

import pytest

from app.sources.base import BudgetSpent
from app.sources.budget import CallBudget


def test_no_limits_means_unlimited() -> None:
    budget = CallBudget()
    for _ in range(1000):
        budget.spend()
    assert budget.left() is None and budget.made == 1000


def test_daily_limit_counts_calls_made_earlier_today() -> None:
    budget = CallBudget(daily_limit=10)
    budget.start(used_today=8, used_total=500)
    budget.spend()
    budget.spend()
    assert budget.left() == 0
    with pytest.raises(BudgetSpent, match="daily call budget of 10 used up"):
        budget.spend()
    assert budget.made == 2  # the refused call isn't counted


def test_the_tighter_of_the_two_limits_wins() -> None:
    budget = CallBudget(daily_limit=5, total_limit=450)
    budget.start(used_today=0, used_total=448)
    assert budget.left() == 2
    budget.spend()
    budget.spend()
    with pytest.raises(BudgetSpent, match="lifetime call budget of 450"):
        budget.spend()


def test_start_resets_the_calls_made() -> None:
    budget = CallBudget(daily_limit=3)
    budget.spend()
    budget.start(used_today=1, used_total=1)
    assert (budget.made, budget.left()) == (0, 2)


def test_a_zero_limit_allows_nothing() -> None:
    with pytest.raises(BudgetSpent):
        CallBudget(daily_limit=0).spend()

"""A call budget: how many requests a keyed search API may still get (spec FR-8b, ADR 0026).

Free API keys come with a *quota*: Adzuna allows 250 calls a day, and Jooble's free key allows
500 calls in its whole lifetime. Once a quota is spent, the key stops working (for the day, or
for good), so the app keeps its own count and stops a little before the limit.

This class is only the counter. It knows nothing about the database: the refresh loads the
calls already made (`start`), the HTTP layer calls `spend()` before every request (retries
too), and the refresh saves `made` afterwards (app/ingest/call_counts.py).
"""

from dataclasses import dataclass

from app.sources.base import BudgetSpent


@dataclass
class CallBudget:
    daily_limit: int | None = None  # calls per UTC day; None = no daily limit
    total_limit: int | None = None  # calls ever, for keys with a lifetime quota; None = no limit
    used_today: int = 0  # calls made earlier today, before this fetch (loaded by start())
    used_total: int = 0  # calls made ever, before this fetch
    made: int = 0  # calls made since start()

    def start(self, used_today: int, used_total: int) -> None:
        self.used_today, self.used_total, self.made = used_today, used_total, 0

    def left(self) -> int | None:
        """Calls that may still be made, or None when nothing limits them."""
        limits = [
            limit - used
            for limit, used in (
                (self.daily_limit, self.used_today),
                (self.total_limit, self.used_total),
            )
            if limit is not None
        ]
        return max(0, min(limits) - self.made) if limits else None

    def spend(self) -> None:
        """Count one request, or raise BudgetSpent (before it's sent) if none are left."""
        if self.left() == 0:
            raise BudgetSpent(self.spent_reason())
        self.made += 1

    def spent_reason(self) -> str:
        if self.total_limit is not None and self.used_total + self.made >= self.total_limit:
            return f"lifetime call budget of {self.total_limit} used up"
        return f"daily call budget of {self.daily_limit} used up; it resets at midnight UTC"

"""When a job counts as closed (spec FR-7). Pure functions, so every rule is tested without a DB.

Open/closed is tracked on each source link. A board's refresh compares the links it has stored
with the ids in that board's *full* listing (not just the jobs that matched a dashboard's
keywords, or refreshing a "designer" dashboard would close every data job):

    close  = stored open ids   - ids in today's listing   (only when the fetch can be trusted)
    reopen = stored closed ids & ids in today's listing   (always: it's positive evidence)

A job is closed only when every one of its links is closed, so a job still listed on one site
stays open. For full listings, time alone never closes anything: a week with the laptop off
changes nothing. See ADR 0008.

Search APIs (Adzuna, Jooble, The Muse) return only the results of a query, so a job missing from
them proves nothing. Their links close by age instead (FR-7 b, ADR 0026): once the job's posting
date is older than `search.max_age_days`, the same window the filters keep. A company board
listing the same job keeps the job open, because a job closes only when all its links have.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.ingest.run import BoardResult


@dataclass(frozen=True)
class BoardPlan:
    close: set[str]  # external ids whose links should be closed
    reopen: set[str]  # external ids whose links should be reopened


def can_close(result: BoardResult) -> str | None:
    """None if this board's fetch can close jobs; otherwise why it can't (shown in the run log)."""
    if not result.full_listing:
        return "source returns search results, not the full listing"
    if result.error is not None:
        return "fetch failed"
    if result.unknown_ids:
        # A job without a readable id might be one we have stored; we can't tell which.
        return f"{result.unknown_ids} job(s) had no readable id"
    if not result.seen_ids:
        # A board with open jobs suddenly returning none is more likely an API glitch than a
        # company removing every job at once. Those jobs close at the next non-empty fetch.
        return "board returned no jobs"
    return None


def plan_board(
    open_ids: set[str], closed_ids: set[str], seen_ids: set[str], closing_allowed: bool
) -> BoardPlan:
    return BoardPlan(
        close=(open_ids - seen_ids) if closing_allowed else set(),
        reopen=closed_ids & seen_ids,
    )


def plan_by_age(
    open_ids: set[str],
    closed_ids: set[str],
    seen_ids: set[str],
    posted_at: dict[str, datetime],
    now: datetime,
    max_age_days: int | None,
) -> BoardPlan:
    """Closing for a search source: links whose job is older than `max_age_days` close, and a
    closed link seen again reopens unless it's too old (so nothing closes and reopens in one go).
    `max_age_days=None` means search links never close. `posted_at` is by external id."""
    too_old = (
        {id_ for id_, posted in posted_at.items() if now - posted > timedelta(days=max_age_days)}
        if max_age_days is not None
        else set()
    )
    return BoardPlan(close=open_ids & too_old, reopen=(closed_ids & seen_ids) - too_old)


def job_closed_at(link_closed_ats: list[datetime | None]) -> datetime | None:
    """A job is open (None) while any link is open; otherwise it closed with its last link."""
    if not link_closed_ats or any(closed_at is None for closed_at in link_closed_ats):
        return None
    return max(closed_at for closed_at in link_closed_ats if closed_at is not None)

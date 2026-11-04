"""Requests made to each budgeted source, per UTC day (spec FR-8b, ADR 0026).

The counts are what a source's CallBudget is checked against: the refresh reads them before a
fetch and adds the fetch's calls right after it, in a commit of its own, so calls are counted
even if saving the jobs then fails (the quota was spent either way).
"""

from datetime import date

from sqlalchemy import func
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import Session, select

from app.models import SourceCallCount


def calls_on(session: Session, source: str, day: date) -> int:
    count = session.get(SourceCallCount, (source, day))
    return count.calls if count else 0


def calls_ever(session: Session, source: str) -> int:
    total = session.exec(
        select(func.sum(SourceCallCount.calls)).where(SourceCallCount.source == source)
    ).one()
    return int(total or 0)


def add_calls(session: Session, source: str, day: date, calls: int) -> None:
    """Add `calls` to the day's count in one statement.

    INSERT ... ON CONFLICT DO UPDATE SET calls = calls + n is an *atomic increment*: the database
    adds to whatever is stored at that moment, so the CLI and the API refreshing at the same time
    can't overwrite each other's counts (read-add-write in Python could).
    """
    if calls <= 0:
        return
    statement = insert(SourceCallCount).values(source=source, day=day, calls=calls)
    statement = statement.on_conflict_do_update(
        index_elements=["source", "day"],
        set_={"calls": SourceCallCount.calls + statement.excluded.calls},  # type: ignore[operator]
    )
    session.execute(statement)

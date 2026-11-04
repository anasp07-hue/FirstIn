"""What search-API adapters (Adzuna, Jooble, The Muse) share (Stage 9b, ADR 0026).

A search API returns a *slice* of jobs for a query, not a company's full listing. So these
adapters set `full_listing = False` (a job missing from the results isn't closed; it closes by
age instead, app/ingest/closing.py), use a fixed `board` name, and may stop partway: some APIs
have small quotas, and a page or keyword after the first can fail. What they found before that
is kept, marked incomplete (`stop_partway`).
"""

from typing import Protocol, runtime_checkable

from app.sources.base import BudgetSpent, FetchIncomplete, JobSource, RawJob, SourceError
from app.sources.budget import CallBudget


@runtime_checkable
class SearchSource(JobSource, Protocol):
    """A JobSource that searches a server-side index instead of reading a full listing."""

    # The source's call budget (quota), or None when it has none. The refresh loads today's count
    # into it before fetching and saves the calls it made afterwards.
    budget: CallBudget | None
    # The source's own settings that decide what it returns (e.g. "country=us"), as text. A change
    # starts its since-date over (app/ingest/search_window.py).
    search_settings: str


def stop_partway(
    raws: list[RawJob], error: BudgetSpent | SourceError, succeeded: bool, done: str
) -> FetchIncomplete | BudgetSpent | SourceError:
    """The exception to raise when a search stops early: FetchIncomplete with what it found so
    far if at least one request `succeeded`, or else the error itself (then the source shows as
    "not run" or "failed").

    `done` says how far it got, e.g. "3 of 10 keywords".
    """
    if not succeeded:
        return error
    return FetchIncomplete(raws, f"stopped after {done}: {error}")

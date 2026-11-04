"""The per-source run log (spec FR-8): one row per board per refresh. Plus the per-day count of
calls to keyed search APIs, which their quotas are checked against (FR-8b, ADR 0026)."""

from datetime import date, datetime

from sqlalchemy import Column, ForeignKey, Integer, Text
from sqlmodel import Field, SQLModel

from app.models.base import UTCDateTime


class SourceRun(SQLModel, table=True):
    __tablename__ = "source_run"

    id: int | None = Field(default=None, primary_key=True)
    # Which dashboard's refresh this was. SET NULL keeps the history when a dashboard is deleted.
    dashboard_id: int | None = Field(
        default=None,
        sa_column=Column(Integer, ForeignKey("dashboard.id", ondelete="SET NULL"), index=True),
    )
    source: str
    board: str
    started_at: datetime = Field(sa_type=UTCDateTime)
    finished_at: datetime = Field(sa_type=UTCDateTime)
    fetched: int = 0  # jobs the source returned
    matched: int = 0  # passed this dashboard's keywords and filters
    skipped: int = 0  # couldn't be read, so not stored
    new: int = 0  # new jobs stored
    updated: int = 0  # stored jobs whose details changed
    closed: int = 0  # links closed because the listing no longer has them
    reopened: int = 0  # closed links that came back
    # A run is one of: failed (`error` set), not run (`not_run_reason` set: no API key, call budget
    # used up, nothing configured), or ok (both None). An ok run of a search API can still be
    # `incomplete_reason`: it stopped partway, kept what it found, and searches again next time.
    error: str | None = Field(default=None, sa_type=Text)  # None = the fetch succeeded
    not_run_reason: str | None = Field(default=None, sa_type=Text)
    incomplete_reason: str | None = Field(default=None, sa_type=Text)
    # Why this run couldn't close jobs, e.g. "fetch failed"; None = closing was allowed.
    close_skipped_reason: str | None = None


class SourceCallCount(SQLModel, table=True):
    """How many requests went to one source on one UTC day, retries included.

    Its own table rather than a SourceRun column: a dry run writes no SourceRun, and one fetch
    may later serve several dashboards (Stage 9a2), whose runs would each count it.
    """

    __tablename__ = "source_call_count"

    source: str = Field(primary_key=True)
    day: date = Field(primary_key=True)  # UTC, the day most quotas reset on
    calls: int = 0

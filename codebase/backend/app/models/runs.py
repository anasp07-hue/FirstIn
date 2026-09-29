"""The per-source run log (spec FR-8): one row per board per refresh."""

from datetime import datetime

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
    error: str | None = Field(default=None, sa_type=Text)  # None = the fetch succeeded
    # Why this run couldn't close jobs, e.g. "fetch failed"; None = closing was allowed.
    close_skipped_reason: str | None = None

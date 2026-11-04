"""Since-dates for search APIs (spec FR-8b, ADR 0026).

A *watermark* remembers how far a search has got, so the next one asks only for what's newer
(an incremental fetch). One row per dashboard and search source: the start of its last search
that finished and was saved, and a fingerprint of what was searched, so a change to keywords or
filters starts over with the full window.
"""

from datetime import datetime

from sqlalchemy import Column, ForeignKey, Integer, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.models.base import UTCDateTime


class SearchWatermark(SQLModel, table=True):
    __tablename__ = "search_watermark"
    __table_args__ = (UniqueConstraint("dashboard_id", "source", "board"),)

    id: int | None = Field(default=None, primary_key=True)
    dashboard_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("dashboard.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    source: str
    board: str
    query_hash: str  # sha256 of what decides the results (app/ingest/search_window.py)
    last_searched_at: datetime = Field(sa_type=UTCDateTime)  # when that search started

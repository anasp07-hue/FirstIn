"""The user's own tracking of a job: status, applied date and notes (spec FR-24, §5).

One row per job, created the first time the user changes something. A job with no row is "new".
The row belongs to the canonical job, so a job found by two dashboards shares one status.
"""

from datetime import datetime

from sqlalchemy import Column, ForeignKey, Integer, Text
from sqlmodel import Field, SQLModel

from app.models.base import UTCDateTime

STATUSES = ("new", "saved", "applied", "interviewing", "offer", "rejected", "archived")


class Application(SQLModel, table=True):
    __tablename__ = "application"

    id: int | None = Field(default=None, primary_key=True)
    job_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("job.id", ondelete="CASCADE"), nullable=False, unique=True
        )
    )
    status: str = "new"  # one of STATUSES
    applied_at: datetime | None = Field(default=None, sa_type=UTCDateTime)
    notes: str = Field(default="", sa_type=Text)
    updated_at: datetime = Field(sa_type=UTCDateTime)

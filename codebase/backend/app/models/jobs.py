"""Jobs and where they're listed (spec FR-6, FR-7, §5).

    job (one per real job)  1 ──< job_source_link (one per source listing of it)

A job found on Greenhouse and on Lever is one `job` row with two links. Open/closed lives on
each link; `Job.closed_at` is a stored copy of "every link is closed", kept in step with the
links in the same transaction (see app/ingest/closing.py).
"""

from datetime import datetime

from sqlalchemy import Column, ForeignKey, Index, Integer, Text, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.models.base import UTCDateTime


class Job(SQLModel, table=True):
    __tablename__ = "job"

    id: int | None = Field(default=None, primary_key=True)
    # company|title|location, normalized (app/ingest/dedupe.py). Unique, so the database itself
    # guarantees one row per real job. Set once, when the job is first stored.
    canonical_key: str = Field(unique=True)
    title: str
    company: str
    location: str | None = None  # all locations joined with " / "
    remote: bool | None = None  # None = unknown
    employment_type: str | None = None  # a JobType value, or None = undecided
    salary_min: int | None = None
    salary_max: int | None = None
    salary_currency: str | None = None
    description: str = Field(sa_type=Text)
    posted_at: datetime | None = Field(default=None, sa_type=UTCDateTime)  # earliest seen
    first_seen_at: datetime = Field(sa_type=UTCDateTime)
    closed_at: datetime | None = Field(default=None, sa_type=UTCDateTime)  # None = open


class JobSourceLink(SQLModel, table=True):
    __tablename__ = "job_source_link"
    __table_args__ = (
        UniqueConstraint("source", "external_id"),
        Index("ix_job_source_link_source_board", "source", "board"),
    )

    id: int | None = Field(default=None, primary_key=True)
    job_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("job.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    source: str  # "greenhouse"
    board: str  # "stripe"; a board's refresh can only close its own links
    external_id: str  # the source's id for this listing
    url: str
    first_seen_at: datetime = Field(sa_type=UTCDateTime)
    last_seen_at: datetime = Field(sa_type=UTCDateTime)
    closed_at: datetime | None = Field(default=None, sa_type=UTCDateTime)  # None = still listed

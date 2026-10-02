"""The stored match score (spec FR-11, §5): one current score per job."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Column, ForeignKey, Integer
from sqlmodel import Field, SQLModel

from app.models.base import UTCDateTime


class MatchScore(SQLModel, table=True):
    __tablename__ = "match_score"

    id: int | None = Field(default=None, primary_key=True)
    # Unique: re-scoring replaces the row, so a job never has two scores.
    job_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("job.id", ondelete="CASCADE"), nullable=False, unique=True
        )
    )
    total: int  # 0-100
    priority: str  # a Priority value: high | medium | low
    # Components are 0-1; None = couldn't be computed for this job.
    semantic: float | None = None
    keyword: float | None = None
    requirements: float | None = None
    explanation_json: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    # What the score was computed from: the resume, the scoring config (weights, thresholds,
    # skills) and the job. If any differs from today's value the score is stale and gets
    # recomputed (FR-12).
    resume_version: str
    config_version: str
    job_version: str
    scored_at: datetime = Field(sa_type=UTCDateTime)

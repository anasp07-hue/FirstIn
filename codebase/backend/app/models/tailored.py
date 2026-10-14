"""Tailored resumes (spec FR-19, §5): every version kept, numbered per job.

A row is written only for a tailoring that produced a resume; a rejected attempt saves nothing.
Each row keeps what's needed to show it later even if the master resume changes: the tailored
resume itself, the piece-by-piece changes against the master *as it was then*, the ATS check and
the files' paths (under `generated/`, named by job and version).
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Column, ForeignKey, Integer, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.models.base import UTCDateTime


class TailoredResume(SQLModel, table=True):
    __tablename__ = "tailored_resume"
    __table_args__ = (UniqueConstraint("job_id", "version"),)

    id: int | None = Field(default=None, primary_key=True)
    job_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("job.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    version: int  # 1, 2, 3 ... per job; a new tailoring never replaces an old one
    content_json: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))  # TailoredContent
    changes_json: list[Any] = Field(sa_column=Column(JSON, nullable=False))  # list[Change]
    violations_json: list[Any] = Field(sa_column=Column(JSON, nullable=False))  # list[Violation]
    ats_json: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))  # AtsReport
    coverage_json: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    # Relative to the generated/ folder; None if that format failed to render.
    pdf_path: str | None = None
    docx_path: str | None = None
    provider: str
    model: str
    resume_version: str  # the master resume it was made from (changes when the resume does)
    created_at: datetime = Field(sa_type=UTCDateTime)

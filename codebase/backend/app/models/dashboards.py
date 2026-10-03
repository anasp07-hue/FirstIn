"""Dashboards: saved keyword searches, and which jobs each one found (spec FR-5a, FR-6).

    dashboard 1 ──< dashboard_job >── 1 job

`dashboard_job` is a join table. Its primary key is (dashboard_id, job_id), so the database
refuses to add the same job to a dashboard twice, and a job found by two dashboards is still
one `job` row with two `dashboard_job` rows. Deleting a dashboard deletes only its
`dashboard_job` rows (ON DELETE CASCADE); the jobs stay.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Column, ForeignKey, Integer
from sqlmodel import Field, SQLModel

from app.models.base import UTCDateTime


class Dashboard(SQLModel, table=True):
    __tablename__ = "dashboard"

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(unique=True)
    # The keywords exactly as the user entered them (after dropping blanks and repeats), not
    # expanded: keyword groups are applied at refresh time, so editing a group affects every
    # dashboard. Assign a new list to change it; SQLAlchemy doesn't notice .append().
    keywords: list[str] = Field(sa_type=JSON)
    # "Include similar listings": also match each keyword's keyword-group synonyms.
    include_similar: bool = True
    created_at: datetime = Field(sa_type=UTCDateTime)
    last_refreshed_at: datetime | None = Field(default=None, sa_type=UTCDateTime)
    # The dashboard's saved view of the jobs table (see app/api/schemas.py DashboardFilters),
    # stored as JSON so the UI can add a filter without a migration.
    filters_json: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSON, nullable=False)
    )
    # When the user last opened it; jobs added after this are "new since last visit".
    last_viewed_at: datetime | None = Field(default=None, sa_type=UTCDateTime)


class DashboardJob(SQLModel, table=True):
    __tablename__ = "dashboard_job"

    dashboard_id: int = Field(
        sa_column=Column(Integer, ForeignKey("dashboard.id", ondelete="CASCADE"), primary_key=True)
    )
    job_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("job.id", ondelete="CASCADE"), primary_key=True, index=True
        )
    )
    added_at: datetime = Field(sa_type=UTCDateTime)

"""Database tables (SQLModel). Importing this package registers every table on
SQLModel.metadata, which Alembic and the tests rely on."""

from app.models import base  # noqa: F401  (sets the naming convention first)
from app.models.dashboards import Dashboard, DashboardJob
from app.models.jobs import Job, JobSourceLink
from app.models.runs import SourceRun

__all__ = ["Dashboard", "DashboardJob", "Job", "JobSourceLink", "SourceRun"]

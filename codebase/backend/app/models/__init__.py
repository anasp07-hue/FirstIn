"""Database tables (SQLModel). Importing this package registers every table on
SQLModel.metadata, which Alembic and the tests rely on."""

from app.models import base  # noqa: F401  (sets the naming convention first)
from app.models.applications import Application
from app.models.dashboards import Dashboard, DashboardJob
from app.models.embeddings import Embedding
from app.models.jobs import Job, JobSourceLink
from app.models.llm_cache import JobTypeGuess, SimilarTitle
from app.models.llm_calls import LLMCall
from app.models.runs import SourceCallCount, SourceRun
from app.models.scores import MatchScore
from app.models.search import SearchWatermark
from app.models.tailored import TailoredResume

__all__ = [
    "Application",
    "Dashboard",
    "DashboardJob",
    "Embedding",
    "Job",
    "JobSourceLink",
    "JobTypeGuess",
    "LLMCall",
    "MatchScore",
    "SearchWatermark",
    "SimilarTitle",
    "SourceCallCount",
    "SourceRun",
    "TailoredResume",
]

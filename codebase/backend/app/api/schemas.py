"""The API contract: every request and response body (spec §6).

Routers return these Pydantic models, never database rows. That keeps the contract separate from
the tables (a column can be renamed without breaking the frontend), keeps heavy or private
fields out of responses by default, and gives /docs and the generated TypeScript types one
precise description of each shape.
"""

from datetime import UTC, datetime
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, Field, field_validator

from app.models.applications import STATUSES
from app.scoring.types import Explanation, Priority
from app.tailoring.ats_check import AtsReport
from app.tailoring.changes import Change
from app.tailoring.types import (
    CoverageReport,
    Problem,
    Suggestion,
    TailoringGuide,
    Violation,
)

ApplicationStatus = Literal[
    "new", "saved", "applied", "interviewing", "offer", "rejected", "archived"
]
assert get_args(ApplicationStatus) == STATUSES  # the Literal and the model list agree


class Message(BaseModel):
    detail: str


# ---- dashboards -------------------------------------------------------------------------------


Keyword = Annotated[str, Field(max_length=100)]


class DashboardFilters(BaseModel):
    """A dashboard's saved view of the jobs table. The same names as the `GET /jobs` query
    parameters; the frontend applies them when the dashboard opens."""

    priority: list[Priority] = Field(default=[], max_length=3)
    min_score: int | None = Field(default=None, ge=0, le=100)
    source: list[Annotated[str, Field(max_length=50)]] = Field(default=[], max_length=50)
    status: list[ApplicationStatus] = Field(default=[], max_length=7)
    remote: bool | None = None


class DashboardCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100, examples=["Data internships"])
    keywords: list[Keyword] = Field(
        min_length=1, max_length=20, examples=[["data engineer", "analytics engineer"]]
    )
    include_similar: bool = True
    filters: DashboardFilters = DashboardFilters()


class DashboardUpdate(BaseModel):
    """Only the fields that are sent change."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    keywords: list[Keyword] | None = Field(default=None, min_length=1, max_length=20)
    include_similar: bool | None = None
    filters: DashboardFilters | None = Field(
        default=None, description="Replaces the saved filters."
    )


class DashboardOut(BaseModel):
    id: int
    name: str
    keywords: list[str]
    include_similar: bool
    created_at: datetime
    last_refreshed_at: datetime | None
    last_viewed_at: datetime | None
    filters: DashboardFilters
    open_jobs: int
    total_jobs: int
    new_jobs: int = Field(
        description="Open jobs added since the dashboard was last viewed (all of them if never)."
    )
    similar_titles: dict[str, list[str]] = Field(
        default={},
        description=(
            "Related titles the LLM suggested per keyword, searched when include_similar is on. "
            "A keyword is missing until a refresh has asked about it."
        ),
    )


Title = Annotated[str, Field(max_length=100)]


class SimilarTitlesUpdate(BaseModel):
    keyword: Keyword = Field(min_length=1, examples=["software engineer"])
    titles: list[Title] = Field(max_length=20, examples=[["backend engineer"]])

    @field_validator("keyword")
    @classmethod
    def _not_blank(cls, keyword: str) -> str:
        keyword = " ".join(keyword.split())
        if not keyword:
            raise ValueError("keyword can't be blank")
        return keyword


class SimilarTitlesOut(BaseModel):
    keyword: str
    titles: list[str] = Field(description="What was kept: two to five words each, at most 8.")


class RefreshBoardOut(BaseModel):
    source: str
    board: str
    fetched: int
    matched: int
    skipped: int
    new: int
    updated: int
    closed: int
    reopened: int
    error: str | None = Field(description="Null when the fetch worked.")
    not_run_reason: str | None = Field(
        description="Why the source didn't run (no API key, call budget used up); not a failure."
    )
    incomplete_reason: str | None = Field(
        description="Why a search source stopped partway; what it found was still saved."
    )


class RefreshOut(BaseModel):
    keywords: list[str] = Field(description="The keywords searched, after keyword groups.")
    boards: list[RefreshBoardOut]
    boards_ok: int
    boards_failed: int
    boards_not_run: int = Field(description="Sources skipped on purpose: no key, no budget left.")
    scoring: str | None = Field(description="Why new jobs weren't scored, if they weren't.")


# ---- jobs -------------------------------------------------------------------------------------


class ScoreOut(BaseModel):
    total: int = Field(ge=0, le=100)
    priority: Priority
    semantic: float | None = Field(description="0-1; null = couldn't be computed")
    keyword: float | None
    requirements: float | None
    scored_at: datetime
    explanation: Explanation


class JobSummary(BaseModel):
    """One row of the jobs table. The description is left out; fetch /jobs/{id} for it."""

    id: int
    title: str
    company: str
    location: str | None
    remote: bool | None
    employment_type: str | None
    posted_at: datetime | None
    first_seen_at: datetime
    closed: bool
    sources: list[str]
    url: str | None = Field(
        description="The listing to open (the first source that still lists it)."
    )
    score: int | None = Field(description="0-100; null = not scored yet")
    priority: Priority | None
    status: ApplicationStatus


class JobPage(BaseModel):
    items: list[JobSummary]
    total: int
    page: int
    page_size: int
    pages: int


class SourceLinkOut(BaseModel):
    source: str
    board: str
    url: str
    closed: bool


class ApplicationOut(BaseModel):
    status: ApplicationStatus
    applied_at: datetime | None
    notes: str
    updated_at: datetime | None


class DashboardRef(BaseModel):
    id: int
    name: str


class JobDetail(BaseModel):
    id: int
    title: str
    company: str
    location: str | None
    remote: bool | None
    employment_type: str | None
    salary_min: int | None
    salary_max: int | None
    salary_currency: str | None
    description: str = Field(description="Plain text (HTML is stripped when a job is stored).")
    posted_at: datetime | None
    first_seen_at: datetime
    closed_at: datetime | None
    links: list[SourceLinkOut]
    dashboards: list[DashboardRef]
    score: ScoreOut | None
    application: ApplicationOut


class ApplicationPatch(BaseModel):
    """Only the fields that are sent change. Moving to "applied" stamps applied_at with now
    unless you send one; send `applied_at: null` to clear it."""

    status: ApplicationStatus | None = None
    notes: str | None = Field(default=None, max_length=20_000)
    applied_at: datetime | None = None

    @field_validator("applied_at")
    @classmethod
    def _assume_utc(cls, value: datetime | None) -> datetime | None:
        # "2026-10-01T00:00:00" has no timezone; the database refuses those as ambiguous.
        return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value


class JobImport(BaseModel):
    """Manual add: you copy the listing's text in; nothing is fetched from the URL."""

    url: str = Field(max_length=2048, examples=["https://example.com/careers/123"])
    title: str = Field(min_length=1, max_length=500)
    company: str = Field(min_length=1, max_length=500)
    description: str = Field(min_length=1, max_length=50_000)
    location: str | None = Field(default=None, max_length=500)
    remote: bool | None = None
    dashboard_id: int | None = Field(
        default=None, description="Also add the job to this dashboard."
    )


class JobImportOut(BaseModel):
    job: JobDetail
    created: bool = Field(description="False when this listing was already stored.")
    attached: bool = Field(
        default=False,
        description="True when it matched a job already stored from another source: the "
        "pasted text wasn't used, that job's details were kept.",
    )
    scoring: str | None = Field(description="Why the job wasn't scored, if it wasn't.")


# ---- sources and stats ------------------------------------------------------------------------


class SourceRunOut(BaseModel):
    id: int
    dashboard_id: int | None
    source: str
    board: str
    started_at: datetime
    finished_at: datetime
    fetched: int
    matched: int
    skipped: int
    new: int
    updated: int
    closed: int
    reopened: int
    error: str | None = Field(description="Why the fetch failed; null = it didn't fail.")
    not_run_reason: str | None = Field(
        description="Why the source didn't run (no API key, call budget used up); not a failure."
    )
    incomplete_reason: str | None = Field(
        description="Why a search source stopped partway; what it found was still saved."
    )
    close_skipped_reason: str | None


SourceState = Literal["ok", "failed", "not_run", "incomplete"]
ProblemState = Literal["failed", "not_run", "incomplete"]  # a BoardHealth is never "ok"


class BoardHealth(BaseModel):
    """One board's most recent run, when it didn't simply succeed."""

    source: str
    board: str
    state: ProblemState = Field(
        description="failed = the fetch failed; not_run = skipped on purpose (no key, no budget, "
        "turned off); incomplete = a search stopped partway (what it found was saved)."
    )
    reason: str | None = Field(description="The error, or why it didn't run or stopped.")
    last_run_at: datetime


class SourceSummary(BaseModel):
    """A source's boards by the state of their most recent run (ADR 0030)."""

    source: str
    boards: int
    ok: int
    failed: int
    not_run: int
    incomplete: int
    last_run_at: datetime = Field(description="When this source's newest run finished.")


class DayCount(BaseModel):
    day: str = Field(description="YYYY-MM-DD, UTC")
    source: str
    jobs: int


class StatsOut(BaseModel):
    total_jobs: int
    open_jobs: int
    average_score: float | None
    by_priority: dict[str, int]
    by_status: dict[str, int]
    found_per_day: list[DayCount] = Field(
        description="New listings per source per day, last 30 days."
    )
    sources: list[SourceSummary] = Field(description="One row per source, e.g. greenhouse.")
    problems: list[BoardHealth] = Field(
        description="Every board whose most recent run failed, didn't run or stopped partway."
    )


# ---- tailoring guide --------------------------------------------------------------------------


class TailoringGuideOut(BaseModel):
    guide: TailoringGuide
    # Whether the stored score was computed from the current resume, config and job. None: the
    # job isn't scored yet. False: the score panel is older than this guide (run a rescore).
    score_current: bool | None


class ExplainOut(BaseModel):
    suggestions: list[Suggestion]
    dropped: int  # suggestions removed by the checks (e.g. naming a skill you don't show)
    model: str


class TailoredFile(BaseModel):
    format: Literal["pdf", "docx"]
    download_name: str  # "Firstname_Lastname_Company_Title.pdf" (FR-17)
    available: bool  # False if that format failed to render, or the file is gone


class TailoredResumeSummary(BaseModel):
    id: int
    job_id: int
    version: int
    created_at: datetime
    model: str
    ats_passed: bool  # both files read back cleanly (FR-18a)
    coverage_before: float | None  # skill coverage, 0-1
    coverage_after: float | None
    # Made from the master resume as it is now. None: the resume can't be read right now.
    resume_current: bool | None


class TailoredResumeOut(TailoredResumeSummary):
    changes: list[Change]  # piece by piece, against the master as it was when this was made
    violations: list[Violation]  # what the fabrication check put back
    ats: AtsReport
    coverage: CoverageReport | None
    files: list[TailoredFile]


class TailorOut(BaseModel):
    resume: TailoredResumeOut | None  # the new version; None when nothing was saved
    problems: list[Problem]  # why nothing was saved (bad structure, or the listing steered it)
    model: str


# ---- scores -----------------------------------------------------------------------------------


class RecomputeOut(BaseModel):
    scoring: str | None = Field(
        description=(
            "None: every out-of-date score was recomputed. Otherwise why scoring didn't run, or "
            "what it skipped (e.g. embeddings while Ollama is down)."
        )
    )

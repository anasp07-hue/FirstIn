"""Tailored resumes: make one, list a job's versions, read one, download its files (FR-14..19).

Making one runs the local model (30-90 s), so it shares the "model busy" lock with Explain more,
and holds no database session while the model works. Files are found from the database row by
id, never from anything in the request, and must sit inside the generated folder.
"""

import logging

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlmodel import col, select

from app.api.deps import (
    MODEL_BUSY,
    ConfigDep,
    EngineDep,
    LLMDep,
    SessionDep,
    current_resume_version,
    model_lock,
    scoring_context_or_503,
)
from app.api.jobs import NOT_FOUND, get_job_or_404
from app.api.schemas import (
    Message,
    TailoredFile,
    TailoredResumeOut,
    TailoredResumeSummary,
    TailorOut,
)
from app.config import AppConfig
from app.llm import LLMError, LLMOutputError
from app.models import Job, TailoredResume
from app.tailoring.ats_check import AtsReport
from app.tailoring.changes import Change
from app.tailoring.render import download_name
from app.tailoring.service import JobNotFound, resume_file, tailor_job
from app.tailoring.types import CoverageReport, TailoredContent, Violation

log = logging.getLogger(__name__)
router = APIRouter(tags=["tailored resumes"])
MEDIA = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
NO_RESUME = {404: {"model": Message, "description": "No tailored resume with this id."}}


@router.post(
    "/jobs/{job_id}/tailor",
    summary="Tailor your resume for this job (the local model, 30-90 s)",
    description=(
        "The model picks and orders your bullets; every fact comes from your master resume, and "
        "anything it adds is put back (ADR 0020). The PDF and DOCX are rendered and read back "
        "(the ATS check), and saved as the job's next version. A reply that can't be used saves "
        "nothing: `resume` is null and `problems` says why."
    ),
    responses={
        **NOT_FOUND,
        409: {"model": Message, "description": "The local model is busy with another request."},
        503: {"model": Message, "description": "The resume, config or model is unavailable."},
    },
)
def tailor(job_id: int, engine: EngineDep, config: ConfigDep, llm: LLMDep) -> TailorOut:
    if not model_lock.acquire(blocking=False):
        raise HTTPException(status.HTTP_409_CONFLICT, MODEL_BUSY)
    try:
        ctx = scoring_context_or_503(config, llm)
        outcome = tailor_job(engine, llm, ctx, config, job_id)
    except JobNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "job not found") from None
    except LLMOutputError as error:
        log.warning("tailor for job %s: %s", job_id, error)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "the model's reply couldn't be used; try again"
        ) from None
    except LLMError as error:  # written to be actionable: "start Ollama", "ollama pull ..."
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(error)) from None
    finally:
        model_lock.release()
    if outcome.saved is None:
        return TailorOut(resume=None, problems=outcome.result.problems, model=outcome.result.model)
    resume = _out(outcome.saved, outcome.job, config, ctx.resume_version)
    return TailorOut(resume=resume, problems=[], model=outcome.result.model)


@router.get(
    "/jobs/{job_id}/resumes",
    summary="This job's tailored resumes, newest first",
    responses=NOT_FOUND,
)
def versions(job_id: int, session: SessionDep, config: ConfigDep) -> list[TailoredResumeSummary]:
    get_job_or_404(session, job_id)
    rows = session.exec(
        select(TailoredResume)
        .where(TailoredResume.job_id == job_id)
        .order_by(col(TailoredResume.version).desc())
    ).all()
    current = current_resume_version(config)
    return [_summary(row, current) for row in rows]


@router.get(
    "/resumes/{resume_id}",
    summary="One tailored resume: what changed, the ATS check, its files",
    responses=NO_RESUME,
)
def read(resume_id: int, session: SessionDep, config: ConfigDep) -> TailoredResumeOut:
    row = _row_or_404(session, resume_id)
    job = session.get(Job, row.job_id)
    assert job is not None  # the row is deleted with its job
    return _out(row, job, config, current_resume_version(config))


@router.get(
    "/resumes/{resume_id}/download",
    summary="Download a tailored resume as PDF or DOCX",
    description="Named like Firstname_Lastname_Company_Title.pdf (FR-17).",
    response_class=FileResponse,
    responses={
        **NO_RESUME,
        200: {"content": {MEDIA["pdf"]: {}, MEDIA["docx"]: {}}},
    },
)
def download(
    resume_id: int,
    session: SessionDep,
    config: ConfigDep,
    format: str = Query("pdf", pattern="^(pdf|docx)$"),
) -> FileResponse:
    row = _row_or_404(session, resume_id)
    path = resume_file(config, row.pdf_path if format == "pdf" else row.docx_path)
    if path is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"this version has no {format} file")
    job = session.get(Job, row.job_id)
    assert job is not None
    return FileResponse(path, media_type=MEDIA[format], filename=_download_name(row, job, format))


def _row_or_404(session: SessionDep, resume_id: int) -> TailoredResume:
    row = session.get(TailoredResume, resume_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "tailored resume not found")
    return row


def _summary(row: TailoredResume, current: str | None) -> TailoredResumeSummary:
    assert row.id is not None
    coverage = CoverageReport.model_validate(row.coverage_json) if row.coverage_json else None
    return TailoredResumeSummary(
        id=row.id,
        job_id=row.job_id,
        version=row.version,
        created_at=row.created_at,
        model=row.model,
        ats_passed=AtsReport.model_validate(row.ats_json).passed,
        coverage_before=coverage.skills_before if coverage else None,
        coverage_after=coverage.skills_after if coverage else None,
        resume_current=None if current is None else row.resume_version == current,
    )


def _out(
    row: TailoredResume, job: Job, config: AppConfig, current: str | None
) -> TailoredResumeOut:
    files = [
        TailoredFile(
            format=fmt,
            download_name=_download_name(row, job, fmt),
            available=resume_file(config, path) is not None,
        )
        for fmt, path in (("pdf", row.pdf_path), ("docx", row.docx_path))
    ]
    return TailoredResumeOut(
        **_summary(row, current).model_dump(),
        changes=[Change.model_validate(c) for c in row.changes_json],
        violations=[Violation.model_validate(v) for v in row.violations_json],
        ats=AtsReport.model_validate(row.ats_json),
        coverage=CoverageReport.model_validate(row.coverage_json) if row.coverage_json else None,
        files=files,
    )


def _download_name(row: TailoredResume, job: Job, fmt: str) -> str:
    name = TailoredContent.model_validate(row.content_json).resume.contact.name
    return download_name(name, job.company, job.title, fmt)

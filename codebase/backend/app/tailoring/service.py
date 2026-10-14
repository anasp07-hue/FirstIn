"""Tailor a saved job's resume and keep the result as a new version (spec FR-14..FR-19).

One call: read the job, ask the model (30-90 s), check and assemble the reply, render the PDF and
DOCX, read them back (the ATS check), write the files and add a `TailoredResume` row with the next
version number. The API's "Tailor resume" button and `python -m app.tailoring tailor` both call
`tailor_job`, so they behave the same.

No database session is open while the model works (ADR 0015): the job is copied out first and the
row is written in its own short transaction at the end. A reply with problems (bad structure, or
the listing steered the model) saves nothing; the caller shows why.
"""

import os
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, func
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.config import AppConfig
from app.llm import LLMProvider
from app.models import Job, TailoredResume
from app.scoring.context import ScoringContext
from app.tailoring.ats_check import render_and_check
from app.tailoring.changes import changes
from app.tailoring.similarity import piece_similarity
from app.tailoring.tailor import tailor
from app.tailoring.types import TailorResult

SAVE_ATTEMPTS = 3


class JobNotFound(Exception):
    pass


@dataclass
class TailorOutcome:
    result: TailorResult  # what the model chose and the checks found
    saved: TailoredResume | None  # the new version; None when the reply was rejected
    job: Job  # a detached copy of the job (its title and company name the download)


def tailor_job(
    engine: Engine, llm: LLMProvider, ctx: ScoringContext, config: AppConfig, job_id: int
) -> TailorOutcome:
    """Raises JobNotFound, or LLMError when the model can't be used."""
    with Session(engine) as session:
        job = session.get(Job, job_id)
        if job is None:
            raise JobNotFound(job_id)
        # A detached copy: the session closes before the model works.
        listing = Job(
            title=job.title,
            company=job.company,
            location=job.location,
            description=job.description,
            remote=job.remote,
            employment_type=job.employment_type,
        )

    similarity = piece_similarity(
        engine, llm, ctx.resume, listing.title, listing.company, listing.description
    )
    result = tailor(
        llm,
        ctx,
        title=listing.title,
        company=listing.company,
        location=listing.location,
        description=listing.description,
        similarity=similarity,
        tailoring=config.tailoring,
    )
    if result.content is None:
        return TailorOutcome(result=result, saved=None, job=listing)

    tailored = result.content.resume
    rendered = render_and_check(
        tailored,
        listing,
        ctx.matcher,
        ctx.candidate,
        config.tailoring.page_size,
        config.tailoring.section_order,
    )
    fields = {
        "job_id": job_id,
        "content_json": result.content.model_dump(mode="json"),
        "changes_json": [c.model_dump(mode="json") for c in changes(result, ctx.resume)],
        "violations_json": [v.model_dump(mode="json") for v in result.violations],
        "ats_json": rendered.report.model_dump(mode="json"),
        "coverage_json": result.coverage.model_dump(mode="json") if result.coverage else None,
        "provider": llm.name,
        "model": result.model,
        "resume_version": ctx.resume_version,
    }
    for attempt in range(SAVE_ATTEMPTS):
        try:
            row = _save(engine, config, fields, rendered.pdf, rendered.docx)
            break
        except IntegrityError:
            # Another run (the CLI next to the dashboard) took this version number first.
            if attempt == SAVE_ATTEMPTS - 1:
                raise
    return TailorOutcome(result=result, saved=row, job=listing)


def _save(
    engine: Engine,
    config: AppConfig,
    fields: dict[str, Any],
    pdf: bytes | None,
    docx: bytes | None,
) -> TailoredResume:
    """Write the files and the row for the job's next version, or neither.

    File names carry a random part ("v3-1f2e3d4c.pdf"), so a file left by a crash, an old database
    or another run can never block a later one; and if anything fails, the files written so far
    are removed, so no file is left without its row.
    """
    job_id = fields["job_id"]
    written: list[Path] = []
    with Session(engine) as session:
        latest = session.exec(
            select(func.max(TailoredResume.version)).where(TailoredResume.job_id == job_id)
        ).one()
        version = (latest or 0) + 1
        stem = f"v{version}-{secrets.token_hex(4)}"
        paths: dict[str, str] = {}
        try:
            for extension, data in (("pdf", pdf), ("docx", docx)):
                if data is not None:
                    path = config.generated_path / f"job-{job_id}" / f"{stem}.{extension}"
                    write_private(path, data)
                    written.append(path)
                    paths[extension] = path.relative_to(config.generated_path).as_posix()
            row = TailoredResume(
                **fields,
                version=version,
                pdf_path=paths.get("pdf"),
                docx_path=paths.get("docx"),
                created_at=datetime.now(UTC),
            )
            session.add(row)
            session.commit()
        except BaseException:
            for path in written:
                path.unlink(missing_ok=True)
            raise
        session.refresh(row)
        session.expunge(row)
        return row


def write_private(path: Path, data: bytes) -> None:
    """Write a new file only you can read (your resume is in it). Refuses to overwrite: creating
    it exclusively also means an existing file's looser permissions can't be kept."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as file:
        file.write(data)


def resume_file(config: AppConfig, relative: str | None) -> Path | None:
    """A saved version's file on disk, or None if it's missing or would point outside the
    generated folder. The path comes from the database row, never from a request, and is
    checked anyway."""
    if not relative:
        return None
    root = config.generated_path.resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return None
    return path

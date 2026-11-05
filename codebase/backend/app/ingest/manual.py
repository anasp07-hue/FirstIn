"""Manual add (spec FR-4): the user pastes a listing's URL and text. Nothing is fetched.

The job is stored as source "manual" with an id made from its URL, so pasting the same URL twice
finds the first copy. If the same company/title/location is already stored from a board, the
manual link attaches to that job instead of creating a duplicate (the canonical key, ADR 0008).
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.ingest.dedupe import canonical_key
from app.ingest.store import BoardCounts, add_to_dashboard, job_for_new_listing
from app.models import Job, JobSourceLink
from app.sources.base import Listing
from app.sources.job_type import classify_job_type

MANUAL = "manual"


@dataclass
class ImportResult:
    job: Job
    created: bool
    # The listing matched a job already stored from another source (by canonical key): the
    # manual link was attached to it, and that job's details were kept, not the pasted text.
    attached: bool = False


def import_listing(
    session: Session, listing: Listing, dashboard_id: int | None, now: datetime
) -> ImportResult:
    """Store the listing, add it to the dashboard if one is given, and commit.

    Two requests importing the same URL at once can both miss the existing link; the database's
    unique constraint then rejects the second, which retries and finds the first one's job.
    """
    try:
        return _import_listing(session, listing, dashboard_id, now)
    except IntegrityError:
        session.rollback()
        return _import_listing(session, listing, dashboard_id, now)


def _import_listing(
    session: Session, listing: Listing, dashboard_id: int | None, now: datetime
) -> ImportResult:
    existing = session.exec(
        select(JobSourceLink).where(
            JobSourceLink.source == listing.source,
            JobSourceLink.external_id == listing.external_id,
        )
    ).first()
    if existing is not None:
        job = session.get(Job, existing.job_id)
        assert job is not None
        created, attached = False, False
    else:
        # The same real job already stored (from a board) keeps its details: pasted text must not
        # overwrite what a source gave. The manual link is just attached to it.
        key = canonical_key(listing.company, listing.title, listing.location)
        job = session.exec(select(Job).where(Job.canonical_key == key)).first()
        attached = job is not None
        if job is None:
            job = job_for_new_listing(session, listing, now, BoardCounts())
        assert job.id is not None
        session.add(
            JobSourceLink(
                job_id=job.id,
                source=listing.source,
                board=listing.board,
                external_id=listing.external_id,
                url=listing.url,
                first_seen_at=now,
                last_seen_at=now,
            )
        )
        created = True
    assert job.id is not None
    if dashboard_id is not None:
        add_to_dashboard(session, dashboard_id, job.id, now)
    session.commit()
    session.refresh(job)
    return ImportResult(job, created, attached)


def manual_listing(
    url: str,
    title: str,
    company: str,
    description: str,
    location: str | None,
    remote: bool | None,
    now: datetime,
) -> Listing:
    """Build the Listing (which also cleans control characters and checks the URL)."""
    return Listing(
        source=MANUAL,
        board=MANUAL,
        external_id=hashlib.sha256(url.strip().encode()).hexdigest()[:32],
        url=url.strip(),
        title=title.strip(),
        company=company.strip(),
        location=(location or "").strip() or None,
        remote=remote,
        employment_type=classify_job_type(title, None),
        salary_min=None,
        salary_max=None,
        salary_currency=None,
        description=description.strip(),
        posted_at=now,
    )

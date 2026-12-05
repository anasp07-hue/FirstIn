"""Merge jobs stored twice from different sources (ADR 0033).

New listings find their copy on arrival (`store.find_same_job`). Jobs stored before that rule,
or before a better-ranked source arrived, stay as two rows until this runs:

    uv run python -m app.ingest --merge-duplicates [--dry-run]

Each open job is checked against the open jobs with the same company and title from other
sources, with the same rule as on arrival: a compatible location and exactly one candidate. The
job whose best link ranks higher (a company board over a search API's snippet) is *kept*; the
other's links, dashboards, application status and tailored resumes move to it, and its row is
deleted (its score goes with it; the kept job is rescored as usual). A pair where both jobs have
an application status or tailored resumes is skipped and reported: merging would have to pick
one of your notes or renumber your versions, so that's yours to decide.
"""

from dataclasses import dataclass

from sqlalchemy.dialects.sqlite import insert
from sqlmodel import Session, col, select

from app.ingest.store import link_order, recompute_closed_at, same_job_elsewhere
from app.models import Application, DashboardJob, Job, JobSourceLink, TailoredResume
from app.sources.base import UNVERIFIED_SOURCES


@dataclass
class Merge:
    kept: Job
    removed: Job
    skipped_reason: str | None = None  # set: left as two jobs


def _links(session: Session, job_id: int) -> list[JobSourceLink]:
    return list(session.exec(select(JobSourceLink).where(JobSourceLink.job_id == job_id)))


def _best_link(session: Session, job_id: int) -> tuple[int, bool, int]:
    return min(link_order(link) for link in _links(session, job_id))


def find_duplicates(session: Session) -> list[tuple[Job, Job]]:
    """(kept, removed) pairs. Each job is in at most one pair."""
    pairs: list[tuple[Job, Job]] = []
    used: set[int] = set()
    jobs = session.exec(select(Job).where(col(Job.closed_at).is_(None)).order_by(col(Job.id)))
    for job in jobs:
        assert job.id is not None
        if job.id in used:
            continue
        links = _links(session, job.id)
        sources = {link.source for link in links}
        if not sources or sources <= UNVERIFIED_SOURCES:
            continue
        # The same rule as on arrival, from each of this job's sources' point of view: the other
        # job must be the only candidate, and have no link from any of them.
        found = [
            same_job_elsewhere(
                session, source, job.company, job.title, job.location, exclude_job=job.id
            )
            for source in sources - UNVERIFIED_SOURCES
        ]
        other_ids = {other.id if other else None for other in found}
        if len(other_ids) != 1 or None in other_ids or other_ids & used:
            continue
        other = found[0]
        assert other is not None and other.id is not None
        other_sources = {link.source for link in _links(session, other.id)}
        if other_sources & sources:
            continue
        # ...and from the other job's side too, or a third posting from this job's source (the
        # same title in another city) would be left behind while the pair merges.
        back = {
            found.id
            if (
                found := same_job_elsewhere(
                    session,
                    source,
                    other.company,
                    other.title,
                    other.location,
                    exclude_job=other.id,
                )
            )
            else None
            for source in other_sources - UNVERIFIED_SOURCES
        }
        if back != {job.id}:
            continue
        kept, removed = sorted(
            (job, other),
            key=lambda j: _best_link(session, j.id),  # type: ignore[arg-type]
        )
        pairs.append((kept, removed))
        used |= {job.id, other.id}
    return pairs


def _conflict(session: Session, kept_id: int, removed_id: int) -> str | None:
    def application(job_id: int) -> Application | None:
        return session.exec(select(Application).where(Application.job_id == job_id)).first()

    def versions(job_id: int) -> int:
        return len(
            session.exec(select(TailoredResume.id).where(TailoredResume.job_id == job_id)).all()
        )

    if application(kept_id) and application(removed_id):
        return "both jobs have an application status or notes"
    if versions(kept_id) and versions(removed_id):
        return "both jobs have tailored resumes"
    return None


def merge_pair(session: Session, kept: Job, removed: Job) -> None:
    """Move everything of `removed` onto `kept` and delete `removed`. The caller commits."""
    assert kept.id is not None and removed.id is not None
    for link in _links(session, removed.id):
        link.job_id = kept.id
    for pair in session.exec(select(DashboardJob).where(DashboardJob.job_id == removed.id)):
        session.execute(
            insert(DashboardJob)
            .values(dashboard_id=pair.dashboard_id, job_id=kept.id, added_at=pair.added_at)
            .on_conflict_do_nothing()
        )
    for row in session.exec(select(Application).where(Application.job_id == removed.id)):
        row.job_id = kept.id
    for row in session.exec(select(TailoredResume).where(TailoredResume.job_id == removed.id)):
        row.job_id = kept.id
    session.flush()
    session.delete(removed)  # its score and leftover dashboard pairs go by ON DELETE CASCADE
    session.flush()
    recompute_closed_at(session, {kept.id})


def merge_duplicates(session: Session, dry_run: bool = False) -> list[Merge]:
    merges = []
    for kept, removed in find_duplicates(session):
        assert kept.id is not None and removed.id is not None
        reason = _conflict(session, kept.id, removed.id)
        merges.append(Merge(kept, removed, reason))
        if reason is None and not dry_run:
            merge_pair(session, kept, removed)
    if not dry_run:
        session.commit()
    return merges

"""Save one board's fetch into the database, idempotently (spec FR-6, FR-7).

*Idempotent* means running it again with the same input changes nothing: a second refresh of the
same listing finds every job already stored and reports new=0, updated=0. The rules:

1. Seen before on this source (same source + external_id)? Update the job's details if they
   changed. This also happens for jobs that don't match this dashboard, since the data is
   already here and it keeps every job fresh.
2. New listing that matches the dashboard? Look for a job with the same canonical key (the same
   real job from another board), or else the one open job from another source with the same
   company and title and a compatible location (`find_same_job`, ADR 0033), and attach to it;
   otherwise store a new job. If that job was
   closed, this is a repost: it reopens, and takes the repost's details and posting date.

A job listed on several sources has one *owner*: its best-ranked link (company boards before
search APIs, `LINK_RANK`), open before closed, earliest first. Only the owner's listing
overwrites the job's details; the others only fill in what's missing. Without this, two sources
that word a job differently ("Remote (US)" vs "US Remote") would overwrite each other on every
refresh, and `updated` would never reach 0; and Adzuna's 500-character snippet would replace a
company board's full description.
3. Every matching job is added to the dashboard, once (the (dashboard, job) pair is unique).
4. Close links missing from a trustworthy full listing, and reopen ones that came back; a search
   source's links close by age instead (app/ingest/closing.py). A job closes only when all its
   links have.

This is an *upsert* (insert, or update if it exists) done as select-then-write. The UNIQUE
constraints are the safety net: a bug raises IntegrityError instead of storing a duplicate.
The caller owns the transaction, so one board's changes are saved all together or not at all.
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.dialects.sqlite import insert
from sqlmodel import Session, col, select

from app.ingest.closing import can_close, job_closed_at, plan_board, plan_by_age
from app.ingest.dedupe import canonical_key, normalize_company, normalize_title
from app.ingest.places import compatible
from app.ingest.run import BoardResult
from app.models import DashboardJob, Job, JobSourceLink
from app.sources.base import UNVERIFIED_SOURCES, Listing, link_rank

log = logging.getLogger(__name__)

# Details that follow the source. canonical_key and first_seen_at never change once stored.
CONTENT_FIELDS = (
    "title",
    "location",
    "remote",
    "employment_type",
    "salary_min",
    "salary_max",
    "salary_currency",
    "description",
)


@dataclass
class BoardCounts:
    new: int = 0  # jobs stored for the first time
    updated: int = 0  # stored jobs whose details changed
    added: int = 0  # jobs added to this dashboard (new or already stored)
    closed: int = 0  # links closed
    reopened: int = 0  # links reopened
    # Listings whose id is already stored under another board of the same source (the same
    # company configured twice, e.g. "acme" and "Acme"). Skipped, or the save would fail.
    duplicate_ids: int = 0
    close_skipped_reason: str | None = None  # why this board couldn't close jobs


def _is_empty(value: Any) -> bool:
    return value is None or value == ""


def changed_fields(job: Job, listing: Listing, owner: bool = True) -> dict[str, Any]:
    """The fields of `job` that `listing` would change. Pure, so it's tested without a database.

    - An empty value (None or "") never overwrites a known one, so a source without salaries
      or with a blank description can't erase what another source provided.
    - A listing that isn't the job's owner (see the module docstring) only fills empty fields.
    - posted_at only moves earlier. Some sources fall back to "last edited", which moves forward
      on every edit and would push old jobs to the top of a newest-first list.
    """
    updates: dict[str, Any] = {}
    for field in CONTENT_FIELDS:
        incoming, current = getattr(listing, field), getattr(job, field)
        if _is_empty(incoming) or current == incoming:
            continue
        if owner or _is_empty(current):
            updates[field] = incoming
    if listing.posted_at is not None and (
        job.posted_at is None or listing.posted_at < job.posted_at
    ):
        updates["posted_at"] = listing.posted_at
    return updates


def _apply(job: Job, updates: dict[str, Any]) -> None:
    for field, value in updates.items():
        setattr(job, field, value)


def _new_job(listing: Listing, key: str, now: datetime) -> Job:
    job = Job(
        canonical_key=key, company=listing.company, first_seen_at=now, description="", title=""
    )
    _apply(job, changed_fields(job, listing))
    return job


def listing_key(listing: Listing) -> str:
    """The canonical key a new listing is stored or merged under. An unverified source's listing
    gets a key of its own, so it never merges into another source's job (ADR 0029)."""
    key = canonical_key(listing.company, listing.title, listing.location)
    if listing.source in UNVERIFIED_SOURCES:
        key += f"|{listing.source}:{listing.external_id}"
    return key


def find_same_job(session: Session, listing: Listing) -> Job | None:
    """The stored job this new listing is a copy of, if any: same canonical key, or else the
    loose match (`same_job_elsewhere`)."""
    # Autoflush sends this session's pending inserts first, so a second listing with the same key
    # in one batch finds the job the first one just created.
    job = session.exec(select(Job).where(Job.canonical_key == listing_key(listing))).first()
    if job is None and listing.source not in UNVERIFIED_SOURCES:
        job = same_job_elsewhere(
            session, listing.source, listing.company, listing.title, listing.location
        )
    return job


def same_job_elsewhere(
    session: Session,
    source: str,
    company: str,
    title: str,
    location: str | None,
    exclude_job: int | None = None,
) -> Job | None:
    """The one open job from another source with the same company and title (as the canonical
    key normalises them) and a compatible location (app/ingest/places.py). None when there is
    no such job, or more than one: guessing between two would hide a real job (ADR 0008).

    A job with a link from `source` is left out: one source listing a title twice means two
    postings (Stripe's offices), not one. So is an unverified source's job (ADR 0029)."""
    prefix = f"{normalize_company(company)}|{normalize_title(title)}|"
    candidates = session.exec(
        select(Job).where(
            col(Job.canonical_key).startswith(prefix, autoescape=True),
            col(Job.closed_at).is_(None),
        )
    ).all()
    found = []
    for job in candidates:
        if job.id == exclude_job or not compatible(location, job.location):
            continue
        sources = set(
            session.exec(select(JobSourceLink.source).where(JobSourceLink.job_id == job.id)).all()
        )
        if source in sources or not sources - UNVERIFIED_SOURCES:
            continue
        found.append(job)
    return found[0] if len(found) == 1 else None


def job_for_new_listing(
    session: Session, listing: Listing, now: datetime, counts: BoardCounts
) -> Job:
    """The same real job from another board (`find_same_job`), or a newly stored one."""
    key = listing_key(listing)
    job = find_same_job(session, listing)
    if job is None:
        job = _new_job(listing, key, now)
        session.add(job)
        session.flush()  # assigns job.id
        counts.new += 1
        return job

    # The new link owns the job's details only if it outranks every link the job already has
    # (a company board arriving after a search API's snippet, or any board reposting a job whose
    # links have all closed). A snippet never takes over from a board, even a closed one.
    existing = session.exec(
        select(JobSourceLink.source, JobSourceLink.closed_at).where(JobSourceLink.job_id == job.id)
    ).all()
    owner = owns_on_arrival(
        link_rank(listing.source),
        [(link_rank(source), closed_at is not None) for source, closed_at in existing],
    )
    updates = changed_fields(job, listing, owner=owner)
    if owner and job.closed_at is not None:
        # A repost of a closed job. It keeps its row (so the user's status and notes carry
        # over), but takes the new date, or it would sort as old.
        if listing.posted_at is not None and listing.posted_at != job.posted_at:
            updates["posted_at"] = listing.posted_at
    if updates:
        _apply(job, updates)
        counts.updated += 1
    return job


def owns_on_arrival(rank: int, existing: list[tuple[int, bool]]) -> bool:
    """True if a new open link of `rank` becomes its job's owner: it outranks every link the job
    already has, given as (rank, closed). Ties go to the existing link, which came first."""
    return all((rank, False) < link for link in existing)


def link_order(link: JobSourceLink) -> tuple[int, bool, int]:
    """Best link first: by rank, open before closed, then the earliest."""
    return (link_rank(link.source), link.closed_at is not None, link.id or 0)


def add_to_dashboard(session: Session, dashboard_id: int, job_id: int, now: datetime) -> bool:
    """Add the pair if it isn't there yet. True if it was added.

    INSERT ... ON CONFLICT DO NOTHING is SQLite's one-statement upsert: the primary key on
    (dashboard_id, job_id) decides, so there's no separate "does it exist?" query.
    """
    statement = (
        insert(DashboardJob)
        .values(dashboard_id=dashboard_id, job_id=job_id, added_at=now)
        .on_conflict_do_nothing()
    )
    return session.execute(statement).rowcount == 1


def save_board(
    session: Session,
    dashboard_id: int,
    result: BoardResult,
    now: datetime,
    max_age_days: int | None = None,
) -> BoardCounts:
    """`max_age_days` (search.max_age_days) closes a search source's links by age; full listings
    ignore it."""
    counts = BoardCounts()
    links = session.exec(
        select(JobSourceLink).where(
            JobSourceLink.source == result.source, JobSourceLink.board == result.board
        )
    ).all()
    links_by_id = {link.external_id: link for link in links}
    # One query for all their jobs, instead of one per link (the "N+1 queries" problem).
    job_ids = {link.job_id for link in links}
    jobs_by_id = {
        job.id: job for job in session.exec(select(Job).where(col(Job.id).in_(job_ids))).all()
    }
    owners = _content_owners(session, job_ids)
    open_ids = {id_ for id_, link in links_by_id.items() if link.closed_at is None}
    closed_ids = set(links_by_id) - open_ids

    matched_ids = {listing.external_id for listing in result.matched}
    touched_jobs: set[int] = set()  # jobs whose links changed; their closed_at is recomputed

    for listing in _unique_by_id(result.listings):
        link = links_by_id.get(listing.external_id)
        if link is not None:
            job = jobs_by_id[link.job_id]
            if updates := changed_fields(job, listing, owner=owners.get(link.job_id) == link.id):
                _apply(job, updates)
                counts.updated += 1
            link.url = listing.url
        elif listing.external_id in matched_ids:
            if _stored_under_another_board(session, listing):
                log.warning(
                    "skipped %s:%s from board %r: already stored under another board "
                    "(is this company configured twice?)",
                    listing.source,
                    listing.external_id,
                    listing.board,
                )
                counts.duplicate_ids += 1
                continue
            job = job_for_new_listing(session, listing, now, counts)
            assert job.id is not None
            link = JobSourceLink(
                job_id=job.id,
                source=listing.source,
                board=listing.board,
                external_id=listing.external_id,
                url=listing.url,
                first_seen_at=now,
                last_seen_at=now,
            )
            session.add(link)
            links_by_id[listing.external_id] = link
            touched_jobs.add(job.id)
        else:
            continue  # not stored and not a match: nothing to do

        if listing.external_id in matched_ids and add_to_dashboard(
            session, dashboard_id, link.job_id, now
        ):
            counts.added += 1

    counts.close_skipped_reason = can_close(result)
    if result.full_listing:
        plan = plan_board(
            open_ids,
            closed_ids,
            result.seen_ids,
            closing_allowed=counts.close_skipped_reason is None,
        )
    else:
        # By age, on every save, even a failed or skipped fetch: age doesn't depend on it, and
        # the jobs of a source whose key was removed still close in time. An undated job ages
        # from when it was first seen.
        posted_at = {
            id_: jobs_by_id[link.job_id].posted_at or link.first_seen_at
            for id_, link in links_by_id.items()
            if link.job_id in jobs_by_id
        }
        plan = plan_by_age(open_ids, closed_ids, result.seen_ids, posted_at, now, max_age_days)
    for external_id in plan.close:
        links_by_id[external_id].closed_at = now
        touched_jobs.add(links_by_id[external_id].job_id)
    for external_id in plan.reopen:
        links_by_id[external_id].closed_at = None
        touched_jobs.add(links_by_id[external_id].job_id)
    counts.closed, counts.reopened = len(plan.close), len(plan.reopen)

    for external_id in result.seen_ids & links_by_id.keys():
        links_by_id[external_id].last_seen_at = now

    recompute_closed_at(session, touched_jobs)
    return counts


def _stored_under_another_board(session: Session, listing: Listing) -> bool:
    link = session.exec(
        select(JobSourceLink).where(
            JobSourceLink.source == listing.source,
            JobSourceLink.external_id == listing.external_id,
        )
    ).first()
    return link is not None and link.board != listing.board


def _content_owners(session: Session, job_ids: set[int]) -> dict[int, int | None]:
    """job id -> id of the link that owns its details: its best link by `link_order`."""
    owners: dict[int, JobSourceLink] = {}
    for link in session.exec(select(JobSourceLink).where(col(JobSourceLink.job_id).in_(job_ids))):
        current = owners.get(link.job_id)
        if current is None or link_order(link) < link_order(current):
            owners[link.job_id] = link
    return {job_id: link.id for job_id, link in owners.items()}


def _unique_by_id(listings: list[Listing]) -> list[Listing]:
    """A board that lists the same id twice is stored once (the first copy wins)."""
    seen: dict[str, Listing] = {}
    for listing in listings:
        seen.setdefault(listing.external_id, listing)
    return list(seen.values())


def recompute_closed_at(session: Session, job_ids: set[int]) -> None:
    """Keep Job.closed_at equal to "every link is closed" for the jobs whose links changed."""
    if not job_ids:
        return
    link_states: dict[int, list[datetime | None]] = {job_id: [] for job_id in job_ids}
    for link in session.exec(select(JobSourceLink).where(col(JobSourceLink.job_id).in_(job_ids))):
        link_states[link.job_id].append(link.closed_at)
    for job in session.exec(select(Job).where(col(Job.id).in_(job_ids))):
        assert job.id is not None
        job.closed_at = job_closed_at(link_states[job.id])

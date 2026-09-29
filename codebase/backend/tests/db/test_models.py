"""The database enforces the rules itself: foreign keys, cascades, uniqueness, UTC datetimes."""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy.exc import IntegrityError, StatementError
from sqlmodel import Session, select

from app.models import Dashboard, DashboardJob, Job, JobSourceLink, SourceRun

NOW = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)


def add_job(session: Session, key: str = "acme|engineer|") -> Job:
    job = Job(
        canonical_key=key, title="Engineer", company="Acme", description="", first_seen_at=NOW
    )
    session.add(job)
    session.flush()
    return job


def add_dashboard(session: Session, name: str = "Data") -> Dashboard:
    dashboard = Dashboard(name=name, keywords=["data engineer"], created_at=NOW)
    session.add(dashboard)
    session.flush()
    return dashboard


def test_foreign_keys_are_enforced(session: Session) -> None:
    session.add(DashboardJob(dashboard_id=999, job_id=999, added_at=NOW))
    with pytest.raises(IntegrityError, match="FOREIGN KEY"):
        session.flush()


def test_a_job_cannot_be_in_a_dashboard_twice(session: Session) -> None:
    job, dashboard = add_job(session), add_dashboard(session)
    session.add(DashboardJob(dashboard_id=dashboard.id, job_id=job.id, added_at=NOW))
    session.flush()
    session.expunge_all()  # forget the first row, so the second is a real INSERT
    session.add(DashboardJob(dashboard_id=dashboard.id, job_id=job.id, added_at=NOW))
    with pytest.raises(IntegrityError, match="UNIQUE"):
        session.flush()


def test_canonical_key_is_unique(session: Session) -> None:
    add_job(session, "same")
    with pytest.raises(IntegrityError, match="UNIQUE"):
        add_job(session, "same")


def test_source_and_external_id_are_unique(session: Session) -> None:
    job = add_job(session)
    for _ in range(2):
        session.add(
            JobSourceLink(
                job_id=job.id,
                source="greenhouse",
                board="acme",
                external_id="1",
                url="https://example.com/1",
                first_seen_at=NOW,
                last_seen_at=NOW,
            )
        )
    with pytest.raises(IntegrityError, match="UNIQUE"):
        session.flush()


def test_deleting_a_dashboard_keeps_its_jobs_and_run_history(session: Session) -> None:
    job, dashboard = add_job(session), add_dashboard(session)
    session.add(DashboardJob(dashboard_id=dashboard.id, job_id=job.id, added_at=NOW))
    run = SourceRun(
        dashboard_id=dashboard.id,
        source="greenhouse",
        board="acme",
        started_at=NOW,
        finished_at=NOW,
    )
    session.add(run)
    session.commit()

    session.delete(dashboard)
    session.commit()
    session.expire_all()

    assert session.exec(select(DashboardJob)).all() == []
    assert session.exec(select(Job)).one().id == job.id
    assert session.exec(select(SourceRun)).one().dashboard_id is None


def test_datetimes_come_back_in_utc(session: Session) -> None:
    eastern = timezone(timedelta(hours=-4))
    job = add_job(session)
    job.posted_at = datetime(2026, 9, 27, 8, 0, tzinfo=eastern)
    session.commit()
    session.expire_all()
    stored = session.get(Job, job.id)
    assert stored is not None
    assert stored.posted_at == datetime(2026, 9, 27, 12, 0, tzinfo=UTC)
    assert stored.posted_at.tzinfo is UTC


def test_naive_datetimes_are_refused(session: Session) -> None:
    job = add_job(session)
    job.posted_at = datetime(2026, 9, 27, 12, 0)
    with pytest.raises(StatementError, match="naive datetime"):
        session.flush()


def test_keywords_round_trip_as_a_list(session: Session) -> None:
    dashboard = add_dashboard(session)
    dashboard.keywords = ["data engineer", "analytics engineer"]
    session.commit()
    session.expire_all()
    stored = session.get(Dashboard, dashboard.id)
    assert stored is not None
    assert stored.keywords == ["data engineer", "analytics engineer"]
    assert stored.include_similar is True

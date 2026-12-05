"""Merging jobs already stored twice from different sources (app/ingest/merge.py, ADR 0033)."""

from datetime import UTC, datetime

from sqlalchemy import Engine
from sqlmodel import Session, select

from app.dashboards.service import create_dashboard
from app.ingest.merge import merge_duplicates
from app.models import Application, DashboardJob, Job, JobSourceLink, MatchScore

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def add_job(session: Session, id_: int, source: str, location: str, key: str) -> Job:
    """A job stored under its own key, as before the loose merge existed."""
    job = Job(
        id=id_, canonical_key=key, title="Software Engineer Intern", company="Arcesium",
        location=location, description=f"from {source}", first_seen_at=NOW,
    )  # fmt: skip
    session.add(job)
    session.add(
        JobSourceLink(
            job_id=id_,
            source=source,
            board="b",
            external_id=f"{source}-{id_}",
            url="https://example.com",
            first_seen_at=NOW,
            last_seen_at=NOW,
        )  # fmt: skip
    )
    return job


def setup(session: Session) -> int:
    dashboard = create_dashboard(session, "Interns", ["software engineer"], False, NOW).id
    assert dashboard is not None
    add_job(session, 1, "jooble", "New York, NY, US", "arcesium|software engineer intern|a")
    add_job(session, 2, "greenhouse", "New York", "arcesium|software engineer intern|b")
    add_job(session, 3, "greenhouse", "Seattle, WA", "arcesium|software engineer intern|c")
    session.flush()  # jobs before the rows that point at them
    for job_id in (1, 2):
        session.add(DashboardJob(dashboard_id=dashboard, job_id=job_id, added_at=NOW))
    session.commit()
    return dashboard


def test_the_snippet_copy_merges_into_the_board_job(engine: Engine) -> None:
    with Session(engine) as session:
        setup(session)
        session.add(Application(job_id=1, status="saved", notes="looks good", updated_at=NOW))
        session.add(MatchScore(job_id=1, total=80, priority="high", explanation_json={},
                               resume_version="r", config_version="c", job_version="j",
                               scored_at=NOW))  # fmt: skip
        session.commit()
        merges = merge_duplicates(session)
        assert [(m.kept.id, m.removed.id, m.skipped_reason) for m in merges] == [(2, 1, None)]

    with Session(engine) as session:
        assert [job.id for job in session.exec(select(Job))] == [2, 3]
        assert {link.job_id for link in session.exec(select(JobSourceLink))} == {2, 3}
        assert [pair.job_id for pair in session.exec(select(DashboardJob))] == [2]
        (application,) = session.exec(select(Application)).all()
        assert (application.job_id, application.notes) == (2, "looks good")
        assert session.exec(select(MatchScore)).all() == []  # the kept job is rescored


def test_a_dry_run_changes_nothing(engine: Engine) -> None:
    with Session(engine) as session:
        setup(session)
        assert len(merge_duplicates(session, dry_run=True)) == 1
    with Session(engine) as session:
        assert len(session.exec(select(Job)).all()) == 3


def test_two_application_statuses_are_left_for_you(engine: Engine) -> None:
    with Session(engine) as session:
        setup(session)
        for job_id in (1, 2):
            session.add(Application(job_id=job_id, status="saved", updated_at=NOW))
        session.commit()
        (merge,) = merge_duplicates(session)
        assert merge.skipped_reason == "both jobs have an application status or notes"
    with Session(engine) as session:
        assert len(session.exec(select(Job)).all()) == 3


def test_running_it_again_finds_nothing(engine: Engine) -> None:
    with Session(engine) as session:
        setup(session)
        merge_duplicates(session)
        assert merge_duplicates(session) == []

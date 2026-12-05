from datetime import UTC, datetime

import pytest
from sqlmodel import Session, select

from app.config import PriorityThresholds, ScoreWeights, ScoringConfig
from app.models import Job, MatchScore
from app.scoring.service import score_jobs
from tests.scoring.helpers import NO_EVIDENCE_LIMITS, NOW, make_ctx, make_job, make_resume


def add_jobs(session: Session) -> None:
    session.add(make_job(id=None, canonical_key="a", description="Requirements:\n- Python, SQL"))
    session.add(make_job(id=None, canonical_key="b", description="Requirements:\n- Go, Kafka"))
    session.commit()


def scores(session: Session) -> list[MatchScore]:
    return list(session.exec(select(MatchScore).order_by(MatchScore.job_id)))  # type: ignore[arg-type]


def test_every_job_gets_a_score_priority_and_explanation(session: Session) -> None:
    add_jobs(session)
    run = score_jobs(session, make_ctx(), now=NOW)
    rows = scores(session)
    assert (run.scored, run.fresh, len(rows)) == (2, 0, 2)
    for row in rows:
        assert row.priority in {"high", "medium", "low"}
        assert row.explanation_json["summary"]
        assert row.scored_at == NOW
    assert sum(run.priorities.values()) == 2


def test_scoring_twice_changes_nothing(session: Session) -> None:
    add_jobs(session)
    ctx = make_ctx()
    score_jobs(session, ctx, now=NOW)
    first = [(r.id, r.total, r.scored_at) for r in scores(session)]
    run = score_jobs(session, ctx, now=datetime(2026, 11, 1, tzinfo=UTC))
    assert (run.scored, run.fresh) == (0, 2)
    assert [(r.id, r.total, r.scored_at) for r in scores(session)] == first


def test_a_new_job_is_scored_without_touching_the_rest(session: Session) -> None:
    add_jobs(session)
    ctx = make_ctx()
    score_jobs(session, ctx, now=NOW)
    session.add(make_job(id=None, canonical_key="c", description="Requirements:\n- Docker"))
    session.commit()
    run = score_jobs(session, ctx, now=NOW)
    assert (run.scored, run.fresh, len(scores(session))) == (1, 2, 3)


def test_changing_the_resume_rescores_everything(session: Session) -> None:
    add_jobs(session)
    score_jobs(session, make_ctx(config=NO_EVIDENCE_LIMITS), now=NOW)
    before = {r.job_id: r.total for r in scores(session)}
    more_skills = make_resume(skills={"languages": ["Python", "SQL", "Go", "Kafka"]})
    run = score_jobs(session, make_ctx(more_skills, config=NO_EVIDENCE_LIMITS), now=NOW)
    assert run.scored == 2
    after = {r.job_id: r.total for r in scores(session)}
    assert after != before
    assert len(scores(session)) == 2  # replaced, never duplicated


def test_changing_weights_or_thresholds_rescores(session: Session) -> None:
    add_jobs(session)
    score_jobs(session, make_ctx(), now=NOW)
    reweighted = ScoringConfig(weights=ScoreWeights(semantic=0, keyword=1, requirements=0))
    assert score_jobs(session, make_ctx(config=reweighted), now=NOW).scored == 2
    stricter = ScoringConfig(
        weights=reweighted.weights, priority_thresholds=PriorityThresholds(high=99, medium=60)
    )
    assert score_jobs(session, make_ctx(config=stricter), now=NOW).scored == 2


def test_changing_a_job_rescores_only_that_job(session: Session) -> None:
    add_jobs(session)
    ctx = make_ctx()
    score_jobs(session, ctx, now=NOW)
    job = session.exec(select(Job).where(Job.canonical_key == "b")).one()
    job.description = "Requirements:\n- Python"
    session.add(job)
    session.commit()
    run = score_jobs(session, ctx, now=NOW)
    assert (run.scored, run.fresh) == (1, 1)


def test_force_recomputes_everything(session: Session) -> None:
    add_jobs(session)
    ctx = make_ctx()
    score_jobs(session, ctx, now=NOW)
    assert score_jobs(session, ctx, force=True, now=NOW).scored == 2


def test_deleting_a_job_deletes_its_score(session: Session) -> None:
    add_jobs(session)
    score_jobs(session, make_ctx(), now=NOW)
    session.execute(Job.__table__.delete())  # type: ignore[attr-defined]
    session.commit()
    assert scores(session) == []


@pytest.mark.parametrize("closed", [True, False])
def test_closed_jobs_are_scored_too(session: Session, closed: bool) -> None:
    session.add(
        make_job(
            id=None, canonical_key="x", closed_at=NOW if closed else None, description="Python"
        )
    )
    session.commit()
    assert score_jobs(session, make_ctx(), now=NOW).scored == 1


def test_changing_the_wanted_job_types_makes_scores_stale(session: Session) -> None:
    add_jobs(session)
    score_jobs(session, make_ctx(), now=NOW)
    run = score_jobs(session, make_ctx(job_types=["internship"]), now=NOW)
    assert run.scored == 2

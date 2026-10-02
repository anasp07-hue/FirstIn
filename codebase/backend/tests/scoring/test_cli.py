import io

from sqlalchemy import Engine
from sqlmodel import Session

from app.config import ScoringConfig
from app.dashboards.service import create_dashboard
from app.models import DashboardJob
from app.scoring.__main__ import show, top
from app.scoring.service import ScoreRun, describe_run, score_all
from tests.scoring.helpers import NOW, make_ctx, make_job


def seed(engine: Engine) -> None:
    with Session(engine) as session:
        dashboard = create_dashboard(session, "Eng", "engineer", True, NOW)
        session.add(
            make_job(id=None, canonical_key="a", description="Requirements:\n- Python, SQL")
        )
        session.add(make_job(id=None, canonical_key="b", description="Requirements:\n- Go, Kafka"))
        session.commit()
        assert dashboard.id is not None
        session.add(DashboardJob(dashboard_id=dashboard.id, job_id=1, added_at=NOW))
        session.commit()
    score_all(engine, make_ctx(config=ScoringConfig()))


def test_show_prints_the_score_and_explanation(engine: Engine) -> None:
    seed(engine)
    out = io.StringIO()
    assert show(engine, 1, out) == 0
    text = out.getvalue()
    assert "Priority" in text and "You show 2 of 2 required skills" in text
    assert "years" in text and "work authorization" in text


def test_show_for_an_unscored_job_says_what_to_run(engine: Engine) -> None:
    out = io.StringIO()
    assert show(engine, 99, out) == 1
    assert "rescore" in out.getvalue()


def test_top_lists_best_first_and_can_filter_by_dashboard(engine: Engine) -> None:
    seed(engine)
    out = io.StringIO()
    top(engine, None, 10, out)
    lines = out.getvalue().splitlines()
    assert len(lines) == 2
    assert int(lines[0].split()[0]) >= int(lines[1].split()[0])

    out = io.StringIO()
    top(engine, "Eng", 10, out)
    assert len(out.getvalue().splitlines()) == 1  # only job 1 is in the dashboard

    out = io.StringIO()
    assert top(engine, "Nope", 10, out) == 1


def test_describe_run_counts_priorities() -> None:
    run = ScoreRun(scored=3, fresh=1)
    run.priorities.update(["high", "high", "low", "medium"])
    assert describe_run(run) == "Scored 3 jobs (1 already up to date). High 2, Medium 1, Low 1."

"""API test fixtures: an app on a throwaway database, with the refresh and scoring faked."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session

from app.api.deps import get_refresher, get_scorer
from app.config import AppConfig
from app.ingest.refresh import RefreshReport
from app.main import create_app
from app.models import Dashboard, DashboardJob, Job, JobSourceLink, MatchScore
from app.scoring.types import Explanation
from tests.fakes import FakeProvider

NOW = datetime(2026, 10, 3, 12, tzinfo=UTC)


@pytest.fixture
def app(engine: Engine) -> FastAPI:
    app = create_app(engine=engine, config=AppConfig(), llm=FakeProvider())
    app.state.refreshed = []
    app.state.scored = []

    def refresher(_: int = 0) -> object:
        def refresh(dashboard_id: int) -> RefreshReport:
            app.state.refreshed.append(dashboard_id)
            return RefreshReport(keywords=["data engineer"])

        return refresh

    def scorer() -> object:
        def score() -> str | None:
            app.state.scored.append(True)
            return None

        return score

    app.dependency_overrides[get_refresher] = refresher
    app.dependency_overrides[get_scorer] = scorer
    return app


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, base_url="http://localhost") as client:
        yield client


def add_dashboard(session: Session, name: str = "Data", keywords: list[str] | None = None) -> int:
    dashboard = Dashboard(name=name, keywords=keywords or ["data"], created_at=NOW)
    session.add(dashboard)
    session.commit()
    assert dashboard.id is not None
    return dashboard.id


def add_job(
    session: Session,
    n: int,
    *,
    title: str | None = None,
    company: str = "Acme",
    source: str = "greenhouse",
    posted_days_ago: int | None = 0,
    score: int | None = None,
    priority: str = "medium",
    dashboard_id: int | None = None,
    closed: bool = False,
    **fields: object,
) -> int:
    job = Job(
        canonical_key=f"key{n}",
        title=title or f"Engineer {n}",
        company=company,
        description=fields.pop("description", f"Description {n}"),  # type: ignore[arg-type]
        posted_at=None if posted_days_ago is None else NOW - timedelta(days=posted_days_ago),
        first_seen_at=NOW,
        closed_at=NOW if closed else None,
        **fields,  # type: ignore[arg-type]
    )
    session.add(job)
    session.flush()
    assert job.id is not None
    session.add(
        JobSourceLink(
            job_id=job.id,
            source=source,
            board=company.lower(),
            external_id=str(n),
            url=f"https://example.com/{n}",
            first_seen_at=NOW,
            last_seen_at=NOW,
            closed_at=NOW if closed else None,
        )
    )
    if score is not None:
        session.add(
            MatchScore(
                job_id=job.id,
                total=score,
                priority=priority,
                semantic=0.5,
                keyword=0.5,
                requirements=0.5,
                explanation_json=Explanation(summary="ok").model_dump(mode="json"),
                resume_version="r",
                config_version="c",
                job_version="j",
                scored_at=NOW,
            )
        )
    if dashboard_id is not None:
        session.add(DashboardJob(dashboard_id=dashboard_id, job_id=job.id, added_at=NOW))
    session.commit()
    return job.id

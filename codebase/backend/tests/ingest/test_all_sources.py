"""Stage 9's "Done when": every real adapter in one refresh (saved fixtures, no live HTTP).

Each source works on its own, a broken source or a missing key is reported without stopping the
others, and refreshing the same dashboard again adds no duplicates.
"""

from collections.abc import Callable
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import Engine, func
from sqlmodel import Session, col, select

from app.config import (
    AdzunaConfig,
    HackerNewsConfig,
    HimalayasConfig,
    JoobleConfig,
    MuseConfig,
    RemoteOKConfig,
    SearchDefaults,
    SimplifyList,
)
from app.ingest.refresh import RefreshReport, refresh_dashboard
from app.models import DashboardJob, Job
from app.sources.adzuna import AdzunaSource
from app.sources.ashby import AshbySource
from app.sources.base import JobSource
from app.sources.greenhouse import GreenhouseSource
from app.sources.himalayas import HimalayasSource
from app.sources.hn import HackerNewsSource
from app.sources.jooble import JoobleSource
from app.sources.lever import LeverSource
from app.sources.muse import MuseSource
from app.sources.remoteok import RemoteOKSource
from app.sources.simplify import SimplifySource
from app.sources.workable import WorkableSource
from tests.ingest.test_cross_source import smartrecruiters
from tests.ingest.test_refresh import NOW, make_dashboard
from tests.sources.helpers import load_fixture, scripted_http

ANYTHING = SearchDefaults(max_age_days=None)
HN = load_fixture("hn.json")
MUSE = load_fixture("muse.json")


def answering(body: Any) -> Callable[[httpx.Request], httpx.Response]:
    return lambda _: httpx.Response(200, json=body)


def http(answer: Callable[[httpx.Request], httpx.Response]):  # type: ignore[no-untyped-def]
    return scripted_http(answer)[0]


def muse_pages(request: httpx.Request) -> httpx.Response:
    number = int(request.url.params["page"])
    if number >= len(MUSE):
        return httpx.Response(200, json={"page": number, "page_count": 2, "results": []})
    return httpx.Response(200, json=MUSE[number])


def hn_api(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/v1/search_by_date":
        return httpx.Response(200, json=HN["search"])
    return httpx.Response(200, json=HN["item"])


def every_source(*, broken: str | None = None, jooble_key: str | None = "key") -> list[JobSource]:
    """All twelve adapters, each on its saved fixture. `broken` makes that source's API answer
    HTTP 503; `jooble_key=None` leaves Jooble without its key."""

    def api(name: str, answer: Callable[[httpx.Request], httpx.Response]):  # type: ignore[no-untyped-def]
        return http((lambda _: httpx.Response(503)) if name == broken else answer)

    internships = SimplifyList(repo="SimplifyJobs/Summer2027-Internships", job_type="internship")
    one_page = {"max_keywords": 1, "max_pages": 1}
    return [
        GreenhouseSource(api("greenhouse", answering(load_fixture("greenhouse.json"))), "acme", "Acme"),  # noqa: E501
        LeverSource(api("lever", answering(load_fixture("lever.json"))), "acme", "Acme"),
        AshbySource(api("ashby", answering(load_fixture("ashby.json"))), "acme", "Acme"),
        smartrecruiters(),
        WorkableSource(api("workable", answering(load_fixture("workable.json"))), "hf", "Hugging Face"),  # noqa: E501
        AdzunaSource(
            api("adzuna", answering(load_fixture("adzuna.json"))),
            AdzunaConfig(**one_page), "id", "key", None,
        ),
        JoobleSource(
            api("jooble", answering(load_fixture("jooble.json"))),
            JoobleConfig(**one_page), jooble_key, None,
        ),
        MuseSource(
            api("muse", muse_pages),
            MuseConfig(categories=["Software Engineering"], levels=["Internship"]), None,
        ),
        HimalayasSource(
            api("himalayas", answering(load_fixture("himalayas.json"))),
            HimalayasConfig(**one_page), None,
        ),
        RemoteOKSource(api("remoteok", answering(load_fixture("remoteok.json"))), RemoteOKConfig()),
        SimplifySource(api("simplify", answering(load_fixture("simplify.json"))), "internships", internships),  # noqa: E501
        HackerNewsSource(api("hn", hn_api), HackerNewsConfig()),
    ]  # fmt: skip


def refresh(
    engine: Engine, dashboard: int, sources: list[JobSource], minutes: int
) -> RefreshReport:
    later = NOW + timedelta(minutes=minutes)
    return refresh_dashboard(engine, dashboard, sources, [], ANYTHING, clock=lambda: later)


def by_source(report: RefreshReport) -> dict[str, Any]:
    return {o.result.source: o for o in report.boards}


def counts(engine: Engine) -> tuple[int, int, int]:
    with Session(engine) as session:
        jobs = session.exec(select(func.count()).select_from(Job)).one()
        on_dashboard = session.exec(select(func.count()).select_from(DashboardJob)).one()
        keys = session.exec(select(func.count(func.distinct(col(Job.canonical_key))))).one()
    return jobs, on_dashboard, keys


def test_every_source_runs_and_a_second_refresh_adds_no_duplicates(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Everything", "engineer, intern, developer, manager")
    first = refresh(engine, dashboard, every_source(), 0)
    results = by_source(first)
    assert len(results) == 12
    problems = {
        s: o.result.error or o.result.not_run_reason
        for s, o in results.items()
        if o.result.error or o.result.not_run_reason
    }
    assert problems == {}
    # Every source found something that matched, so each one is really exercised.
    assert {s for s, o in results.items() if o.counts.added == 0} == set()
    jobs, on_dashboard, keys = counts(engine)
    assert jobs == on_dashboard == keys  # one row per real job, each once on the dashboard

    second = refresh(engine, dashboard, every_source(), 30)
    changed = [
        (o.result.source, o.counts.new, o.counts.updated, o.counts.closed)
        for o in second.boards
        if o.counts.new or o.counts.updated or o.counts.closed
    ]
    assert changed == []
    assert counts(engine) == (jobs, on_dashboard, keys)


def test_a_broken_source_or_missing_key_does_not_stop_the_others(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Everything", "engineer, intern, developer, manager")
    report = refresh(engine, dashboard, every_source(broken="lever", jooble_key=None), 0)
    results = by_source(report)
    assert results["lever"].result.error and "503" in results["lever"].result.error
    assert results["jooble"].result.not_run_reason and not results["jooble"].result.error
    others = {s: o for s, o in results.items() if s not in ("lever", "jooble")}
    assert all(o.result.error is None and o.counts.added > 0 for o in others.values())
    assert report.boards_ok == 10

"""The ingest CLI (dry run and dashboard refresh), with the network replaced by a fake transport."""

import io
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import Engine
from sqlmodel import Session

from app.config import CompanyBoards, SearchDefaults
from app.dashboards.service import DashboardError, create_dashboard
from app.ingest.__main__ import EXIT_FAILED, EXIT_OK, dry_run, main, refresh
from app.ingest.run import build_sources
from app.sources.http import PoliteHttp, make_client
from tests.sources.helpers import load_fixture

NOW = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)


def http_for(routes: dict[str, httpx.Response]) -> PoliteHttp:
    def handler(request: httpx.Request) -> httpx.Response:
        return routes.get(request.url.path, httpx.Response(404))

    return PoliteHttp(make_client(httpx.MockTransport(handler)), sleep=lambda _: None)


def test_dry_run_prints_a_table_and_summary() -> None:
    http = http_for(
        {"/v1/boards/discord/jobs": httpx.Response(200, json=load_fixture("greenhouse.json"))}
    )
    companies = CompanyBoards(greenhouse={"discord": "Discord", "typo": "Typo"})
    out = io.StringIO()
    code = dry_run(["engineer"], companies, SearchDefaults(max_age_days=None), http, NOW, out)
    text = out.getvalue()
    assert code == EXIT_OK
    assert "POSTED" in text and "URL" in text
    assert "Staff Software Engineer, Experimentation Platfo…" in text  # cut to 48 chars
    assert "https://job-boards.greenhouse.io/discord/jobs/8700605002" in text
    assert "2 matching jobs from 1 companies." in text
    assert "Boards: 1 ok, 1 failed" in text
    assert "ERROR: HTTP 404" in text


def test_dry_run_fails_when_every_board_fails() -> None:
    out = io.StringIO()
    companies = CompanyBoards(greenhouse={"typo": "Typo"})
    assert dry_run(["x"], companies, SearchDefaults(), http_for({}), NOW, out) == EXIT_FAILED


def test_dry_run_with_no_companies() -> None:
    out = io.StringIO()
    assert dry_run(["x"], CompanyBoards(), SearchDefaults(), http_for({}), NOW, out) == EXIT_FAILED
    assert "No company boards configured" in out.getvalue()


def test_a_mode_is_required() -> None:
    with pytest.raises(SystemExit):
        main(["--keyword", "engineer"])


def test_dashboard_and_dry_run_cannot_be_combined() -> None:
    with pytest.raises(SystemExit):
        main(["--dry-run", "--dashboard", "Data", "--keyword", "x"])


def test_keyword_is_only_for_dry_runs() -> None:
    with pytest.raises(SystemExit):
        main(["--dashboard", "Data", "--keyword", "x"])


def test_include_similar_and_exact_cannot_be_combined() -> None:
    with pytest.raises(SystemExit):
        main(["--dry-run", "--keyword", "x", "--include-similar", "--exact"])


def test_blank_keyword_is_rejected() -> None:
    with pytest.raises(SystemExit):
        main(["--dry-run", "--keyword", "  "])


def test_dry_run_lists_the_keywords_it_searched() -> None:
    out = io.StringIO()
    companies = CompanyBoards(greenhouse={"typo": "Typo"})
    dry_run(["software engineer", "SDE"], companies, SearchDefaults(), http_for({}), NOW, out)
    assert "Searching job titles for: software engineer, SDE" in out.getvalue()


def test_only_blank_keywords_is_rejected() -> None:
    with pytest.raises(SystemExit):
        main(["--dry-run", "--keyword", " , ", "--keyword", ","])


def test_dry_run_needs_a_keyword() -> None:
    with pytest.raises(SystemExit):
        main(["--dry-run"])


def test_unknown_job_type_flag_is_rejected() -> None:
    with pytest.raises(SystemExit):
        main(["--dry-run", "--keyword", "engineer", "--job-type", "fulltime"])


def test_table_shows_the_job_type() -> None:
    http = http_for(
        {"/v1/boards/discord/jobs": httpx.Response(200, json=load_fixture("greenhouse.json"))}
    )
    out = io.StringIO()
    companies = CompanyBoards(greenhouse={"discord": "Discord"})
    dry_run(["engineer"], companies, SearchDefaults(max_age_days=None), http, NOW, out)
    assert "TYPE" in out.getvalue()
    assert "full-time?" in out.getvalue()  # Greenhouse gives no type: undecided


def test_refresh_saves_jobs_and_a_second_refresh_adds_nothing(engine: Engine) -> None:
    http = http_for(
        {"/v1/boards/discord/jobs": httpx.Response(200, json=load_fixture("greenhouse.json"))}
    )
    sources = build_sources(CompanyBoards(greenhouse={"discord": "Discord", "typo": "Typo"}), http)
    with Session(engine) as session:
        create_dashboard(session, "Eng", "engineer", True, NOW)

    out = io.StringIO()
    assert refresh("Eng", engine, sources, [], SearchDefaults(max_age_days=None), out) == EXIT_OK
    text = out.getvalue()
    assert "Searched job titles for: engineer" in text
    assert "2 jobs added to the dashboard, 2 new overall, 0 updated, 0 closed." in text
    assert "Boards: 1 ok, 1 failed" in text
    assert "greenhouse:typo" in text and "ERROR: HTTP 404" in text

    out = io.StringIO()
    refresh("Eng", engine, sources, [], SearchDefaults(max_age_days=None), out)
    assert "0 jobs added to the dashboard, 0 new overall, 0 updated, 0 closed." in out.getvalue()


def test_refreshing_an_unknown_dashboard_is_an_error(engine: Engine) -> None:
    sources = build_sources(CompanyBoards(greenhouse={"d": "D"}), http_for({}))
    with pytest.raises(DashboardError, match='no dashboard named "Nope"'):
        refresh("Nope", engine, sources, [], SearchDefaults(), io.StringIO())

"""The ingest CLI (dry run and dashboard refresh), with the network replaced by a fake transport."""

import io
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from sqlalchemy import Engine
from sqlmodel import Session

from app.config import (
    AppConfig,
    CompanyBoards,
    HackerNewsConfig,
    HimalayasConfig,
    RemoteOKConfig,
    SearchDefaults,
    SimplifyConfig,
    SourcesConfig,
)
from app.dashboards.service import DashboardError, create_dashboard
from app.ingest.__main__ import EXIT_FAILED, EXIT_OK, dry_run, main, merge_command, refresh
from app.ingest.run import build_sources
from app.sources.http import PoliteHttp, make_client
from tests.fakes import FakeProvider
from tests.scoring.helpers import SKILLS_FILE
from tests.sources.helpers import load_fixture

NOW = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)
# The keyless feeds and lists are always built and would run; these tests are about company
# boards, so they stay off ("not run").
NO_FEEDS = SourcesConfig(
    remoteok=RemoteOKConfig(enabled=False),
    himalayas=HimalayasConfig(enabled=False),
    simplify=SimplifyConfig(enabled=False),
    hn=HackerNewsConfig(enabled=False),
)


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
    code = dry_run(
        ["engineer"],
        companies,
        SearchDefaults(max_age_days=None),
        http,
        NOW,
        out,
        settings=NO_FEEDS,
    )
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
    assert (
        dry_run(["x"], companies, SearchDefaults(), http_for({}), NOW, out, settings=NO_FEEDS)
        == EXIT_FAILED
    )


def test_dry_run_with_no_companies() -> None:
    out = io.StringIO()
    # The search APIs are always built, so there's always something; none of them runs in a
    # dry run without keys or Muse categories, and nothing ran, so it fails.
    code = dry_run(
        ["x"], CompanyBoards(), SearchDefaults(), http_for({}), NOW, out, settings=NO_FEEDS
    )
    assert code == EXIT_FAILED
    assert "Boards: 0 ok, 0 failed, 8 not run" in out.getvalue()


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
    dry_run(
        ["software engineer", "SDE"],
        companies,
        SearchDefaults(),
        http_for({}),
        NOW,
        out,
        settings=NO_FEEDS,
    )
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
    dry_run(
        ["engineer"],
        companies,
        SearchDefaults(max_age_days=None),
        http,
        NOW,
        out,
        settings=NO_FEEDS,
    )
    assert "TYPE" in out.getvalue()
    assert "full-time?" in out.getvalue()  # Greenhouse gives no type: undecided


def test_refresh_saves_jobs_and_a_second_refresh_adds_nothing(engine: Engine) -> None:
    http = http_for(
        {"/v1/boards/discord/jobs": httpx.Response(200, json=load_fixture("greenhouse.json"))}
    )
    sources = build_sources(
        CompanyBoards(greenhouse={"discord": "Discord", "typo": "Typo"}), http, NO_FEEDS
    )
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
    sources = build_sources(CompanyBoards(greenhouse={"d": "D"}), http_for({}), NO_FEEDS)
    with pytest.raises(DashboardError, match='no dashboard named "Nope"'):
        refresh("Nope", engine, sources, [], SearchDefaults(), io.StringIO())


def test_refresh_scores_the_jobs_it_stored(engine: Engine, tmp_path: Path) -> None:
    from sqlmodel import select

    from app.models import MatchScore

    resume = tmp_path / "resume.yaml"
    resume.write_text("contact: {name: A B, email: a@b.co}\nskills: {languages: [Python]}\n")
    config = AppConfig(resume_path=resume, cache_path=tmp_path / "cache")
    config.scoring.skills_file = SKILLS_FILE
    http = http_for(
        {"/v1/boards/discord/jobs": httpx.Response(200, json=load_fixture("greenhouse.json"))}
    )
    sources = build_sources(CompanyBoards(greenhouse={"discord": "Discord"}), http, NO_FEEDS)
    with Session(engine) as session:
        create_dashboard(session, "Eng", "engineer", True, NOW)

    out = io.StringIO()
    search = SearchDefaults(max_age_days=None)
    fake = FakeProvider()
    refresh("Eng", engine, sources, [], search, out, config=config, llm=fake)
    assert "Scored 2 jobs (0 already up to date)." in out.getvalue()
    assert "without embeddings" not in out.getvalue()
    with Session(engine) as session:
        scores = session.exec(select(MatchScore)).all()
        assert len(scores) == 2 and all(score.semantic is not None for score in scores)

    out = io.StringIO()
    refresh("Eng", engine, sources, [], search, out, config=config, llm=fake)
    assert "Scored 0 jobs (2 already up to date)." in out.getvalue()


def test_a_missing_resume_skips_scoring_without_failing_the_refresh(
    engine: Engine, tmp_path: Path
) -> None:
    config = AppConfig(resume_path=tmp_path / "missing.yaml", cache_path=tmp_path / "cache")
    config.scoring.skills_file = SKILLS_FILE
    http = http_for(
        {"/v1/boards/discord/jobs": httpx.Response(200, json=load_fixture("greenhouse.json"))}
    )
    sources = build_sources(CompanyBoards(greenhouse={"discord": "Discord"}), http, NO_FEEDS)
    with Session(engine) as session:
        create_dashboard(session, "Eng", "engineer", True, NOW)
    out = io.StringIO()
    code = refresh(
        "Eng", engine, sources, [], SearchDefaults(max_age_days=None), out, config=config
    )
    assert code == EXIT_OK
    assert "Not scoring jobs" in out.getvalue()


# --- Stage 9a2: --all and the session cache ---


def test_refresh_all_fetches_each_board_once_for_every_dashboard(engine: Engine) -> None:
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        return httpx.Response(200, json=load_fixture("greenhouse.json"))

    http = PoliteHttp(make_client(httpx.MockTransport(handler)), sleep=lambda _: None)
    sources = build_sources(CompanyBoards(greenhouse={"discord": "Discord"}), http, NO_FEEDS)
    with Session(engine) as session:
        create_dashboard(session, "Eng", "engineer", True, NOW)
        create_dashboard(session, "Stock", "stock", True, NOW)
    out = io.StringIO()
    assert refresh(None, engine, sources, [], SearchDefaults(max_age_days=None), out) == EXIT_OK
    text = out.getvalue()
    assert requests == ["/v1/boards/discord/jobs"]
    assert "== Eng ==" in text and "== Stock ==" in text
    assert (
        "company boards saved per host: greenhouse 1 boards by" in text
        and "0 from the cache" in text
    )


def test_refresh_all_without_dashboards_says_how_to_make_one(engine: Engine) -> None:
    sources = build_sources(CompanyBoards(greenhouse={"d": "D"}), http_for({}), NO_FEEDS)
    out = io.StringIO()
    assert refresh(None, engine, sources, [], SearchDefaults(), out) == EXIT_FAILED
    assert "No dashboards yet" in out.getvalue()


def test_a_second_refresh_reads_boards_from_the_cache(engine: Engine, tmp_path: Path) -> None:
    config = AppConfig(resume_path=tmp_path / "missing.yaml", cache_path=tmp_path / "cache")
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        return httpx.Response(200, json=load_fixture("greenhouse.json"))

    http = PoliteHttp(make_client(httpx.MockTransport(handler)), sleep=lambda _: None)
    sources = build_sources(CompanyBoards(greenhouse={"discord": "Discord"}), http, NO_FEEDS)
    with Session(engine) as session:
        create_dashboard(session, "Eng", "engineer", True, NOW)
    search = SearchDefaults(max_age_days=None)
    refresh("Eng", engine, sources, [], search, io.StringIO(), config=config)
    out = io.StringIO()
    refresh("Eng", engine, sources, [], search, out, config=config)
    assert len(requests) == 1
    assert "cached (fetched " in out.getvalue() and "1 from the cache" in out.getvalue()


# --- --merge-duplicates (ADR 0033) ---------------------------------------------------------------


@pytest.mark.parametrize(
    "extra", [["--keyword", "x"], ["--job-type", "internship"], ["--exact"], ["--all"]]
)
def test_merge_duplicates_takes_only_dry_run(extra: list[str]) -> None:
    with pytest.raises(SystemExit):
        main(["--merge-duplicates", *extra])


def test_merge_command_reports_what_it_merged(engine: Engine) -> None:
    from tests.ingest.test_merge import setup

    with Session(engine) as session:
        setup(session)
    out = io.StringIO()
    assert merge_command(engine, dry_run=True, out=out) == EXIT_OK
    assert "would merge #1 into #2" in out.getvalue()
    assert "1 duplicate(s) found." in out.getvalue()

    out = io.StringIO()
    merge_command(engine, dry_run=False, out=out)
    assert "merged #1 into #2" in out.getvalue()
    out = io.StringIO()
    merge_command(engine, dry_run=False, out=out)
    assert out.getvalue() == "0 duplicate(s) merged.\n"

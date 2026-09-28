"""The dry-run CLI, with the network replaced by a fake transport."""

import io
from datetime import UTC, datetime

import httpx
import pytest

from app.config import CompanyBoards, SearchDefaults
from app.ingest.__main__ import EXIT_FAILED, EXIT_OK, dry_run, main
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


def test_without_dry_run_flag_nothing_happens(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--keyword", "engineer"]) == EXIT_FAILED
    assert "Stage 3" in capsys.readouterr().out


def test_blank_keyword_is_rejected() -> None:
    with pytest.raises(SystemExit):
        main(["--dry-run", "--keyword", "  "])


def test_dry_run_lists_the_keywords_it_searched() -> None:
    out = io.StringIO()
    companies = CompanyBoards(greenhouse={"typo": "Typo"})
    dry_run(["software engineer", "SDE"], companies, SearchDefaults(), http_for({}), NOW, out)
    assert "Searching job titles for: software engineer, SDE" in out.getvalue()


def test_blank_repeated_keyword_is_rejected() -> None:
    with pytest.raises(SystemExit):
        main(["--dry-run", "--keyword", "engineer", "--keyword", " "])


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

"""SimplifyJobs' community lists: a full listing with no descriptions (Stage 9d, ADR 0029)."""

import copy
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine

from app.config import SearchDefaults, SimplifyList
from app.ingest.run import process_board
from app.sources.base import Listing, SearchQuery, SourceSkipped
from app.sources.board_urls import board_ref, configured_boards
from app.sources.simplify import SimplifySource
from tests.sources.helpers import fake_http, load_fixture

FIXTURE = load_fixture("simplify.json")
NOW = datetime(2026, 11, 5, tzinfo=UTC)
ANYTHING = SearchDefaults(max_age_days=None)
INTERNSHIPS = SimplifyList(repo="SimplifyJobs/Summer2027-Internships", job_type="internship")
ALL = SearchQuery(keywords=[])


def _ids() -> dict[str, str]:
    """Fixture ids by company, so tests read as company names."""
    return {row["company_name"]: row["id"] for row in FIXTURE}


IDS = _ids()


def source(
    body: Any = None,
    *,
    listing: SimplifyList = INTERNSHIPS,
    enabled: bool = True,
    covered: set[tuple[str, str]] | None = None,
    response: httpx.Response | None = None,
) -> tuple[SimplifySource, list[httpx.Request]]:
    http, seen = fake_http(response or httpx.Response(200, json=FIXTURE if body is None else body))
    simplify = SimplifySource(http, "internships", listing, enabled=enabled, covered_boards=covered)
    return simplify, seen


def listings(covered: set[tuple[str, str]] | None = None) -> dict[str, Listing]:
    simplify, _ = source(covered=covered)
    return {raw.payload["company_name"]: simplify.normalize(raw) for raw in simplify.fetch(ALL)}


def test_it_reads_the_lists_json_file_from_github() -> None:
    simplify, seen = source()
    simplify.fetch(ALL)
    assert [str(request.url) for request in seen] == [
        "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/"
        ".github/scripts/listings.json"
    ]


def test_closed_and_hidden_rows_are_left_out() -> None:
    jobs = listings()
    assert "Renesas Electronics" not in jobs  # active: false
    assert "Geneva Trading" not in jobs  # is_visible: false
    assert len(jobs) == 6


def test_fields_are_mapped() -> None:
    job = listings()["Hearst"]
    assert job.title == "Software Engineer Intern"
    assert job.location == "Carmel, IN"
    assert job.url == "https://job-boards.greenhouse.io/hearst/jobs/4466334009"
    assert job.employment_type == "internship"
    assert job.remote is None  # the list doesn't say
    assert job.posted_at == datetime.fromtimestamp(FIXTURE[0]["date_posted"], UTC)
    assert (job.source, job.board, job.external_id) == ("simplify", "internships", IDS["Hearst"])
    assert job.salary_min is None and job.salary_currency is None


def test_short_city_names_are_expanded() -> None:
    # "SF" wouldn't match a "San Francisco" location filter.
    assert listings()["Databricks"].location == "San Francisco, CA / Mountain View, CA"


def test_the_description_is_the_lists_facts() -> None:
    jobs = listings()
    delta = jobs["Delta Air Lines"].description
    assert "Listed in SimplifyJobs/Summer2027-Internships" in delta
    assert "Terms: Fall 2026" in delta
    assert "Degrees: Bachelor's" in delta
    # Worded so the scoring's sponsorship check reads it (app/scoring/requirements.py).
    assert "Sponsorship: Does Not Offer Sponsorship" in delta
    honeywell = jobs["Honeywell"].description
    assert "Terms" not in honeywell  # "N/A"
    assert "Sponsorship" not in honeywell  # "Other"


def test_the_lists_job_type_applies_when_the_title_doesnt_say() -> None:
    new_grad = SimplifyList(repo="SimplifyJobs/New-Grad-Positions", job_type="full-time")
    row = copy.deepcopy(FIXTURE[0]) | {"title": "Software Engineer"}
    simplify, _ = source([row], listing=new_grad)
    assert simplify.normalize(simplify.fetch(ALL)[0]).employment_type == "full-time"


def test_rows_on_a_board_we_fetch_are_skipped() -> None:
    jobs = listings(covered={("greenhouse", "hearst"), ("lever", "tri")})
    assert "Hearst" not in jobs
    assert "Toyota Research Institute" not in jobs
    assert "Uline" in jobs  # Workday: no board of ours


def test_a_list_of_job_types_not_searched_is_not_run() -> None:
    simplify, seen = source()
    with pytest.raises(SourceSkipped, match="search.job_types"):
        simplify.fetch(SearchQuery(keywords=[], job_types=["full-time"]))
    assert seen == []  # the 13 MB file isn't downloaded


def test_turned_off_is_not_run() -> None:
    simplify, _ = source(enabled=False)
    with pytest.raises(SourceSkipped, match="sources.simplify.enabled"):
        simplify.fetch(ALL)


def test_a_failed_fetch_is_recorded_not_raised() -> None:
    simplify, _ = source(response=httpx.Response(404))
    result = process_board(simplify, SearchQuery(keywords=["x"]), ANYTHING, NOW)
    assert result.error and "404" in result.error


def test_an_unexpected_shape_is_an_error() -> None:
    simplify, _ = source({"listings": []})
    result = process_board(simplify, SearchQuery(keywords=["x"]), ANYTHING, NOW)
    assert result.error == "unexpected response shape from simplify:internships"


def test_a_malformed_row_skips_only_that_row() -> None:
    broken = {"id": "x1", "active": True, "url": "https://example.com/jobs/1"}  # no title
    simplify, _ = source([*FIXTURE, broken])
    result = process_board(simplify, SearchQuery(keywords=["intern"]), ANYTHING, NOW)
    assert result.skipped == 1 and result.ok
    assert len(result.matched) == 6


def test_keywords_are_matched_locally() -> None:
    simplify, _ = source()
    result = process_board(simplify, SearchQuery(keywords=["software engineer"]), ANYTHING, NOW)
    assert [job.company for job in result.matched] == ["Hearst"]


def test_a_job_that_stops_being_active_closes(engine: Engine) -> None:
    from app.ingest.refresh import refresh_dashboard
    from tests.ingest.test_refresh import jobs, make_dashboard

    dashboard = make_dashboard(engine, "Interns", "intern")
    first = refresh_dashboard(engine, dashboard, [source()[0]], [], ANYTHING, clock=lambda: NOW)
    assert first.boards[0].counts.new == 6
    inactive = copy.deepcopy(FIXTURE)
    inactive[0]["active"] = False  # Hearst's internship filled
    later = NOW + timedelta(days=1)
    second = refresh_dashboard(
        engine, dashboard, [source(inactive)[0]], [], ANYTHING, clock=lambda: later
    )
    assert second.boards[0].counts.closed == 1
    closed = [job for job in jobs(engine) if job.closed_at is not None]
    assert [job.company for job in closed] == ["Hearst"]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://job-boards.greenhouse.io/hearst/jobs/4466334009", ("greenhouse", "hearst")),
        ("https://boards.greenhouse.io/Neuralink/jobs/6083322003", ("greenhouse", "neuralink")),
        ("https://boards.greenhouse.io/embed/job_app?for=stripe&token=1", ("greenhouse", "stripe")),
        ("https://boards.greenhouse.io/embed/job_app?token=6866538002", None),  # no company
        ("https://jobs.lever.co/tri/d4184c04/apply", ("lever", "tri")),
        ("https://jobs.ashbyhq.com/interplay/da19ed8a", ("ashby", "interplay")),
        (
            "https://jobs.smartrecruiters.com/RenesasElectronics/7440",
            ("smartrecruiters", "renesaselectronics"),
        ),  # noqa: E501
        ("https://apply.workable.com/eluvio/j/F70F3473E7/apply", ("workable", "eluvio")),
        ("https://apply.workable.com/j/F70F3473E7", None),
        ("https://www.equipmentshare.com/careers/openings/?gh_jid=8319404", None),
        ("https://uline.wd1.myworkdayjobs.com/en-US/Uline_Careers/job/1", None),
        ("not a url at all", None),
    ],
)
def test_board_ref(url: str, expected: tuple[str, str] | None) -> None:
    assert board_ref(url) == expected


def test_configured_boards_are_compared_in_lower_case() -> None:
    from app.config import CompanyBoards

    boards = configured_boards(
        CompanyBoards(greenhouse={"Stripe": "Stripe"}, smartrecruiters={"Acme1": "Acme"})
    )
    assert boards == {("greenhouse", "stripe"), ("smartrecruiters", "acme1")}


def test_null_fields_in_a_hand_edited_row_dont_lose_the_job() -> None:
    row = copy.deepcopy(FIXTURE[0]) | {"sponsorship": None, "degrees": None, "terms": None}
    simplify, _ = source([row])
    job = simplify.normalize(simplify.fetch(ALL)[0])
    assert job.title == "Software Engineer Intern" and "Degrees" not in job.description


def test_a_list_turned_off_since_it_was_cached_does_not_run_from_the_cache(tmp_path: Any) -> None:
    from app.ingest.board_cache import BoardCache, fetch_or_reuse

    cache = BoardCache(tmp_path, timedelta(minutes=60))
    fetched, _ = fetch_or_reuse(source()[0], ALL, cache, NOW)
    assert fetched.raws  # cached now
    internships_only = SearchQuery(keywords=[], job_types=["full-time"])
    for skipped, query in ((source(enabled=False)[0], ALL), (source()[0], internships_only)):
        again, cached_at = fetch_or_reuse(skipped, query, cache, NOW)
        assert again.not_run_reason and not again.raws and cached_at is None

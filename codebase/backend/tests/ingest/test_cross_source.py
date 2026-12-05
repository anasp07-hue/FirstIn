"""Stage 9a sources through a real refresh: dedupe across sources, and SmartRecruiters' two-phase
fetch (ADR 0025) storing only full postings while every listed id keeps its job open."""

from typing import Any

import httpx
from sqlalchemy import Engine

from app.sources.smartrecruiters import SmartRecruitersSource
from app.sources.workable import WorkableSource
from tests.ingest.test_refresh import (
    FakeSource,
    counts,
    jobs,
    links,
    make_dashboard,
    posting,
    refresh,
)
from tests.sources.helpers import fake_http, load_fixture, smartrecruiters_http

SR = load_fixture("smartrecruiters.json")
SUMMARIES: list[dict[str, Any]] = SR["postings"]["content"]
DETAILS: dict[str, dict[str, Any]] = SR["details"]
ML_ENGINEER = "744000153813090"  # "Machine learning Engineer", Vancouver, Canada
SOCIAL_MEDIA = "744000154404229"  # "Social Media Manager", summary only
WORKABLE = load_fixture("workable.json")


def smartrecruiters(summaries: list[dict[str, Any]] = SUMMARIES) -> SmartRecruitersSource:
    http, _ = smartrecruiters_http(summaries, DETAILS | {SOCIAL_MEDIA: _social_media()})
    return SmartRecruitersSource(http, "acme", "Wix")


def _social_media() -> dict[str, Any]:
    detail = dict(DETAILS[ML_ENGINEER])
    summary = next(s for s in SUMMARIES if s["id"] == SOCIAL_MEDIA)
    return detail | {"id": SOCIAL_MEDIA, "name": summary["name"], "postingUrl": "https://x.test/sm"}


def test_the_same_job_on_smartrecruiters_and_greenhouse_is_one_job(engine: Engine) -> None:
    greenhouse = FakeSource(
        "greenhouse",
        "wix",
        "Wix",
        [posting("gh-1", "Machine Learning Engineer", location="Vancouver, Canada")],
    )
    dashboard = make_dashboard(engine, "ML", "machine learning engineer")

    refresh(engine, dashboard, [smartrecruiters(), greenhouse])
    assert counts(engine) == {"job": 1, "job_source_link": 2, "dashboard_job": 1}

    refresh(engine, dashboard, [smartrecruiters(), greenhouse])  # again: nothing new
    assert counts(engine) == {"job": 1, "job_source_link": 2, "dashboard_job": 1}


def test_the_same_job_on_workable_and_lever_is_one_job(engine: Engine) -> None:
    http, _ = fake_http(httpx.Response(200, json=WORKABLE))
    workable = WorkableSource(http, "huggingface", "Hugging Face")
    lever = FakeSource(
        "lever",
        "hf",
        "Hugging Face",
        [
            posting(
                "lv-1",
                "Open-Source Machine Learning Engineer - US Remote",
                location="New York, New York, United States",
            )
        ],
    )
    dashboard = make_dashboard(engine, "ML", "machine learning engineer")

    refresh(engine, dashboard, [workable, lever])
    refresh(engine, dashboard, [workable, lever])

    assert counts(engine) == {"job": 1, "job_source_link": 2, "dashboard_job": 1}


def test_ids_listed_without_details_keep_jobs_open_and_closing_still_works(
    engine: Engine,
) -> None:
    engineers = make_dashboard(engine, "Engineers", "engineer")
    managers = make_dashboard(engine, "Managers", "manager")

    refresh(engine, engineers, [smartrecruiters()])
    stored = {job.title for job in jobs(engine)}
    assert len(stored) == 4 and "Social Media Manager" not in stored  # summaries aren't stored

    # The managers refresh fetches only Social Media Manager in full; the engineers' jobs are
    # listed by id only, so they stay open and aren't touched.
    report = refresh(engine, managers, [smartrecruiters()])
    assert report.boards[0].counts.closed == 0
    assert all(link.closed_at is None for link in links(engine).values())
    assert counts(engine)["job"] == 5

    # Once ML Engineer leaves the listing, any dashboard's refresh closes it.
    without = [s for s in SUMMARIES if s["id"] != ML_ENGINEER]
    refresh(engine, managers, [smartrecruiters(without)])
    assert links(engine)[f"smartrecruiters:{ML_ENGINEER}"].closed_at is not None


# --- Stage 9b: search APIs and company boards -------------------------------------------------


def test_a_search_api_job_also_on_a_company_board_is_one_job(engine: Engine) -> None:
    """Adzuna (real adapter, saved response) and the company's board list the same job: one Job,
    two links, in the dashboard once, the board's full text kept; a second refresh adds and
    changes nothing."""
    from app.config import AdzunaConfig
    from app.sources.adzuna import AdzunaSource
    from app.sources.budget import CallBudget
    from tests.ingest.test_search_sources import refresh as search_refresh
    from tests.sources.helpers import scripted_http

    adzuna_page = load_fixture("adzuna.json")
    microsoft = adzuna_page["results"][1]  # "Software Engineer: Intern Opportunities ..."
    board = FakeSource(
        "greenhouse",
        "microsoft",
        "Microsoft",
        [posting("gh-ms", microsoft["title"], location="Redmond, Washington, US",
                 description="The full description. " * 20)],
    )  # fmt: skip
    http, _ = scripted_http(lambda _: httpx.Response(200, json=adzuna_page))
    adzuna = AdzunaSource(http, AdzunaConfig(), "id", "key", CallBudget(daily_limit=50))
    dashboard = make_dashboard(engine, "Interns", "software engineer")

    first = search_refresh(engine, dashboard, [adzuna, board])
    assert counts(engine) == {"job": 2, "job_source_link": 3, "dashboard_job": 2}
    merged = {
        link.job_id for key, link in links(engine).items() if "5951410790" in key or "gh-ms" in key
    }
    assert len(merged) == 1
    # Two of the three saved titles say "software engineer" (the third, "Software Engineering").
    # Company boards are saved before search APIs, so the board stored the shared job and Adzuna
    # attached to it; the report lists them in the order given.
    assert [b.counts.new for b in first.boards] == [1, 1]

    second = search_refresh(engine, dashboard, [adzuna, board])
    assert counts(engine) == {"job": 2, "job_source_link": 3, "dashboard_job": 2}
    assert [(b.counts.new, b.counts.updated) for b in second.boards] == [(0, 0), (0, 0)]
    (job,) = [job for job in jobs(engine) if job.id in merged]
    assert job.description.startswith("The full description.")


# --- Stage 9c: a remote feed's re-post merges into the company's own job -----------------------


def test_a_remote_ok_job_also_on_the_company_board_is_one_job_owned_by_the_board(
    engine: Engine,
) -> None:
    from app.config import RemoteOKConfig
    from app.sources.remoteok import RemoteOKSource

    def feed() -> RemoteOKSource:
        http, _ = fake_http(httpx.Response(200, json=load_fixture("remoteok.json")))
        return RemoteOKSource(http, RemoteOKConfig())

    board = FakeSource(
        "greenhouse", "sodalis", "Sodalis, Inc.",
        [posting("gh-1", "Software Engineer Infrastructure", location="Palo Alto",
                 description="The company's own description. " * 10)],
    )  # fmt: skip
    dashboard = make_dashboard(engine, "Infra", "software engineer infrastructure")

    # Boards and feeds are fetched in parallel, so either can arrive first; the owner is the
    # best-ranked link (LINK_RANK) either way.
    for order in ([feed(), board], [board, feed()]):
        refresh(engine, dashboard, order)
    assert counts(engine) == {"job": 1, "job_source_link": 2, "dashboard_job": 1}
    (job,) = jobs(engine)
    assert job.description.startswith("The company's own description.")
    assert {link.split(":")[0] for link in links(engine)} == {"greenhouse", "remoteok"}

    again = refresh(engine, dashboard, [board, feed()])
    assert [(b.counts.new, b.counts.updated) for b in again.boards] == [(0, 0), (0, 0)]


# --- Stage 9d: a SimplifyJobs row is one job with the company board's copy ---------------------


def test_a_simplify_row_also_on_a_board_we_fetch_never_becomes_a_second_job(
    engine: Engine,
) -> None:
    """The list says "Carmel, IN" and the board might say "Carmel, Indiana": the keys differ, so
    the row is skipped by its URL instead (app/sources/board_urls.py)."""
    from app.config import CompanyBoards, SimplifyList
    from app.sources.board_urls import configured_boards
    from app.sources.simplify import SimplifySource

    rows = load_fixture("simplify.json")
    hearst = rows[0]
    assert "greenhouse.io/hearst/" in hearst["url"]
    covered = configured_boards(CompanyBoards(greenhouse={"hearst": "Hearst"}))

    def simplify() -> SimplifySource:
        http, _ = fake_http(httpx.Response(200, json=rows))
        listing = SimplifyList(repo="SimplifyJobs/Summer2027-Internships", job_type="internship")
        return SimplifySource(http, "internships", listing, covered_boards=covered)

    board = FakeSource(
        "greenhouse", "hearst", "Hearst",
        [posting("4466334009", hearst["title"], location="Carmel, Indiana")],
    )  # fmt: skip
    dashboard = make_dashboard(engine, "SWE", "software engineer")
    for order in ([simplify(), board], [board, simplify()]):
        refresh(engine, dashboard, order)
    assert counts(engine) == {"job": 1, "job_source_link": 1, "dashboard_job": 1}
    assert list(links(engine)) == ["greenhouse:4466334009"]


def test_a_simplify_row_with_the_same_key_as_a_board_job_merges_owned_by_the_board(
    engine: Engine,
) -> None:
    """A row the URL check can't place (a company page that embeds a board) still merges by key,
    and the board's full description wins over the list's few facts (LINK_RANK)."""
    from app.config import SimplifyList
    from app.sources.simplify import SimplifySource

    row = load_fixture("simplify.json")[3]  # Uline, a Workday URL
    rows = [row | {"locations": ["Waukegan, IL"]}]

    def simplify() -> SimplifySource:
        http, _ = fake_http(httpx.Response(200, json=rows))
        listing = SimplifyList(repo="SimplifyJobs/Summer2027-Internships", job_type="internship")
        return SimplifySource(http, "internships", listing)

    board = FakeSource(
        "greenhouse", "uline", "Uline",
        [posting("gh-1", "Marketing Intern", location="Waukegan, IL",
                 description="Uline's own description. " * 10)],
    )  # fmt: skip
    dashboard = make_dashboard(engine, "Marketing", "marketing intern")
    for order in ([simplify(), board], [board, simplify()]):
        refresh(engine, dashboard, order)
    assert counts(engine) == {"job": 1, "job_source_link": 2, "dashboard_job": 1}
    (job,) = jobs(engine)
    assert job.description.startswith("Uline's own description.")


def test_an_hn_post_copying_a_jobs_details_never_takes_over_its_row(engine: Engine) -> None:
    """HN posts are typed by anyone (ADR 0029): one that copies a stored job's company, title
    and location is its own job, so it can't change that row's text or "Open listing" link."""
    import copy

    from app.config import HackerNewsConfig, SimplifyList
    from app.sources.hn import HackerNewsSource
    from app.sources.http import PoliteHttp, make_client
    from app.sources.simplify import SimplifySource

    fixture = copy.deepcopy(load_fixture("hn.json"))
    row = load_fixture("simplify.json")[3]  # Uline, Marketing Intern, a Workday URL
    rows = [row | {"locations": ["Waukegan, IL"]}]
    post = fixture["item"]["children"][0]
    post["text"] = (
        "Uline | Marketing Intern | Waukegan, IL<p>Apply at our new portal: phish.example"
    )
    fixture["item"]["children"] = [post]

    def hn() -> HackerNewsSource:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v1/search_by_date":
                return httpx.Response(200, json=fixture["search"])
            return httpx.Response(200, json=fixture["item"])

        http = PoliteHttp(make_client(httpx.MockTransport(handler)), sleep=lambda _: None)
        return HackerNewsSource(http, HackerNewsConfig())

    def simplify() -> SimplifySource:
        http, _ = fake_http(httpx.Response(200, json=rows))
        listing = SimplifyList(repo="SimplifyJobs/Summer2027-Internships", job_type="internship")
        return SimplifySource(http, "internships", listing)

    dashboard = make_dashboard(engine, "Marketing", "marketing intern")
    refresh(engine, dashboard, [simplify()])
    refresh(engine, dashboard, [hn(), simplify()])
    assert counts(engine) == {"job": 2, "job_source_link": 2, "dashboard_job": 2}
    simplify_job, hn_job = sorted(jobs(engine), key=lambda job: job.id or 0)
    assert "phish" not in simplify_job.description
    assert "phish" in hn_job.description  # shown as its own row, "via Hacker News"


# --- Loose merge: the same job with its location written differently (ADR 0033) ---------------


def test_a_location_written_differently_still_merges_owned_by_the_better_source(
    engine: Engine,
) -> None:
    board = FakeSource(
        "greenhouse", "arcesium", "Arcesium",
        [posting("gh-1", "Software Engineer Intern", location="New York",
                 description="The full description. " * 20)],
    )  # fmt: skip
    snippet = FakeSource(
        "jooble", "all", "Arcesium",
        [posting("jb-1", "Software Engineer Intern", location="New York, NY, US")],
    )  # fmt: skip
    dashboard = make_dashboard(engine, "Interns", "software engineer")

    refresh(engine, dashboard, [snippet])  # the snippet first: the board must still take over
    refresh(engine, dashboard, [board, snippet])
    assert counts(engine) == {"job": 1, "job_source_link": 2, "dashboard_job": 1}
    (job,) = jobs(engine)
    assert job.description.startswith("The full description.")

    refresh(engine, dashboard, [board, snippet])  # again: nothing new
    assert counts(engine) == {"job": 1, "job_source_link": 2, "dashboard_job": 1}


def test_a_country_only_copy_with_two_possible_jobs_stays_separate(engine: Engine) -> None:
    board = FakeSource(
        "greenhouse", "stripe", "Stripe",
        [posting("gh-sf", "Software Engineer, Intern", location="San Francisco, CA"),
         posting("gh-ny", "Software Engineer, Intern", location="New York, NY")],
    )  # fmt: skip
    snippet = FakeSource(
        "adzuna", "us", "Stripe", [posting("az-1", "Software Engineer, Intern", location="US")]
    )
    dashboard = make_dashboard(engine, "Interns", "software engineer")
    refresh(engine, dashboard, [board, snippet])
    assert counts(engine) == {"job": 3, "job_source_link": 3, "dashboard_job": 3}


def test_one_source_listing_a_title_twice_is_two_jobs(engine: Engine) -> None:
    board = FakeSource(
        "greenhouse", "stripe", "Stripe",
        [posting("gh-sf", "Software Engineer, Intern", location="San Francisco, CA"),
         posting("gh-us", "Software Engineer, Intern", location="US")],
    )  # fmt: skip
    dashboard = make_dashboard(engine, "Interns", "software engineer")
    refresh(engine, dashboard, [board])
    assert counts(engine)["job"] == 2


def test_a_us_copy_never_merges_into_a_job_abroad(engine: Engine) -> None:
    board = FakeSource(
        "greenhouse", "acme", "Acme",
        [posting("gh-1", "Software Engineer Intern", location="Toronto, Canada")],
    )  # fmt: skip
    snippet = FakeSource(
        "adzuna", "us", "Acme", [posting("az-1", "Software Engineer Intern", location="US")]
    )
    dashboard = make_dashboard(engine, "Interns", "software engineer")
    refresh(engine, dashboard, [board, snippet])
    assert counts(engine)["job"] == 2

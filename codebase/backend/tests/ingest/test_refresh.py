"""Refreshing dashboards: idempotent, deduplicated, and closing jobs only on evidence (FR-6, FR-7).

These are the Stage 3 "Done when" criteria. A FakeSource stands in for a job board, so the
tests control exactly what each fetch returns, including failures.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, func
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.config import SearchDefaults
from app.dashboards.service import create_dashboard
from app.ingest.refresh import RefreshReport, refresh_dashboard, refresh_dashboards
from app.ingest.store import changed_fields
from app.models import Dashboard, DashboardJob, Job, JobSourceLink, SourceRun
from app.sources.base import Listing, RawJob, SearchQuery, SourceError, payload_id

NOW = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)
ANYTHING = SearchDefaults(max_age_days=None)


def posting(id_: str, title: str = "Data Engineer", **fields: Any) -> dict[str, Any]:
    return {
        "id": id_,
        "title": title,
        "url": f"https://example.com/jobs/{id_}",
        "location": "New York",
        "description": "Build pipelines.",
        "posted_at": NOW - timedelta(days=1),
        **fields,
    }


class FakeSource:
    """A board whose listing the test sets directly. `fail=True` makes the fetch fail."""

    full_listing = True

    def __init__(self, name: str, board: str, company: str, jobs: list[dict[str, Any]]) -> None:
        self.name = name
        self.board = board
        self.company = company
        self.label = f"{name}:{board}"
        self.jobs = jobs
        self.fail = False
        self.queries: list[SearchQuery] = []  # every fetch's query, so tests can count fetches

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        self.queries.append(query)
        if self.fail:
            raise SourceError(f"HTTP 503 from {self.label}")
        return [
            RawJob(
                source=self.name,
                board=self.board,
                company=self.company,
                payload=job,
                fetched_at=NOW,
            )
            for job in self.jobs
        ]

    def external_id(self, raw: RawJob) -> str:
        return payload_id(raw.payload)

    def normalize(self, raw: RawJob) -> Listing:
        job = raw.payload
        return Listing(
            source=self.name,
            board=self.board,
            external_id=job["id"],
            url=job["url"],
            title=job["title"],
            company=self.company,
            location=job.get("location"),
            remote=job.get("remote"),
            employment_type=job.get("employment_type"),
            salary_min=job.get("salary_min"),
            salary_max=None,
            salary_currency=None,
            description=job["description"],
            posted_at=job.get("posted_at"),
        )


def make_dashboard(engine: Engine, name: str, keywords: str, include_similar: bool = True) -> int:
    with Session(engine) as session:
        dashboard = create_dashboard(session, name, keywords, include_similar, NOW)
        assert dashboard.id is not None
        return dashboard.id


def refresh(
    engine: Engine,
    dashboard_id: int,
    sources: list[FakeSource],
    now: datetime = NOW,
    groups: list[list[str]] | None = None,
) -> RefreshReport:
    return refresh_dashboard(
        engine,
        dashboard_id,
        sources,
        groups or [],
        ANYTHING,
        clock=lambda: now,  # type: ignore[arg-type]
    )


def counts(engine: Engine) -> dict[str, int]:
    with Session(engine) as session:
        return {
            model.__tablename__: session.exec(select(func.count()).select_from(model)).one()  # type: ignore[attr-defined]
            for model in (Job, JobSourceLink, DashboardJob)
        }


def jobs(engine: Engine) -> list[Job]:
    with Session(engine) as session:
        return list(session.exec(select(Job).order_by(Job.id)).all())


def links(engine: Engine) -> dict[str, JobSourceLink]:
    with Session(engine) as session:
        return {
            f"{link.source}:{link.external_id}": link
            for link in session.exec(select(JobSourceLink)).all()
        }


def board_counts(report: RefreshReport) -> list[tuple[int, int]]:
    return [(board.counts.new, board.counts.updated) for board in report.boards]


# --- Done when: refreshing a dashboard twice gives the same row counts -----------------------


def test_refreshing_twice_adds_nothing_the_second_time(engine: Engine) -> None:
    board = FakeSource("greenhouse", "acme", "Acme", [posting("1"), posting("2", "Data Analyst")])
    dashboard = make_dashboard(engine, "Data", "data engineer, data analyst")

    first = refresh(engine, dashboard, [board])
    after_first = counts(engine)
    second = refresh(engine, dashboard, [board], now=NOW + timedelta(hours=1))

    assert after_first == {"job": 2, "job_source_link": 2, "dashboard_job": 2}
    assert counts(engine) == after_first
    assert board_counts(first) == [(2, 0)]
    assert board_counts(second) == [(0, 0)]  # idempotent: nothing new, nothing changed


def test_a_changed_description_updates_the_job_in_place(engine: Engine) -> None:
    board = FakeSource("greenhouse", "acme", "Acme", [posting("1")])
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [board])

    board.jobs = [posting("1", description="Build better pipelines.")]
    report = refresh(engine, dashboard, [board])

    assert board_counts(report) == [(0, 1)]
    assert counts(engine)["job"] == 1
    assert jobs(engine)[0].description == "Build better pipelines."


def test_last_seen_moves_forward_but_first_seen_stays(engine: Engine) -> None:
    board = FakeSource("greenhouse", "acme", "Acme", [posting("1")])
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [board])
    later = NOW + timedelta(days=2)
    refresh(engine, dashboard, [board], now=later)

    link = links(engine)["greenhouse:1"]
    assert (link.first_seen_at, link.last_seen_at) == (NOW, later)
    assert jobs(engine)[0].first_seen_at == NOW


# --- Done when: duplicates across boards merge ----------------------------------------------


def test_the_same_job_on_two_boards_is_one_job_with_two_links(engine: Engine) -> None:
    greenhouse = FakeSource(
        "greenhouse", "acme", "Acme", [posting("gh-1", "Sr. Data Engineer", location="Remote (US)")]
    )
    lever = FakeSource(
        "lever",
        "acme",
        "Acme, Inc.",
        [posting("lv-9", "Senior Data Engineer", location="US Remote", salary_min=150000)],
    )
    dashboard = make_dashboard(engine, "Data", "data engineer")

    report = refresh(engine, dashboard, [greenhouse, lever])

    assert counts(engine) == {"job": 1, "job_source_link": 2, "dashboard_job": 1}
    assert board_counts(report) == [(1, 0), (0, 1)]  # Lever added the salary to the same job
    assert jobs(engine)[0].salary_min == 150000


def test_two_postings_with_the_same_key_on_one_board_merge(engine: Engine) -> None:
    # Two openings of one role: stored as one job with both listings (ADR 0008). Also proves
    # the second lookup finds the job the first created in the same, uncommitted batch.
    board = FakeSource("greenhouse", "acme", "Acme", [posting("1"), posting("2")])
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [board])
    assert counts(engine) == {"job": 1, "job_source_link": 2, "dashboard_job": 1}


def test_a_board_listing_the_same_id_twice_is_stored_once(engine: Engine) -> None:
    board = FakeSource("greenhouse", "acme", "Acme", [posting("1"), posting("1")])
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [board])
    assert counts(engine) == {"job": 1, "job_source_link": 1, "dashboard_job": 1}


# --- Done when: a job can appear in two dashboards as one row -------------------------------


def test_a_job_matching_two_dashboards_is_stored_once(engine: Engine) -> None:
    board = FakeSource("greenhouse", "acme", "Acme", [posting("1", "Data Platform Engineer")])
    data = make_dashboard(engine, "Data", "data platform")
    platform = make_dashboard(engine, "Platform", "platform engineer")

    refresh(engine, data, [board])
    second = refresh(engine, platform, [board])

    assert counts(engine) == {"job": 1, "job_source_link": 1, "dashboard_job": 2}
    assert board_counts(second) == [(0, 0)]
    assert second.boards[0].counts.added == 1


def test_include_similar_uses_keyword_groups_and_exact_does_not(engine: Engine) -> None:
    board = FakeSource("greenhouse", "acme", "Acme", [posting("1", "Software Developer")])
    groups = [["software engineer", "software developer"]]
    exact = make_dashboard(engine, "Exact", "software engineer", include_similar=False)
    similar = make_dashboard(engine, "Similar", "software engineer")

    refresh(engine, exact, [board], groups=groups)
    assert counts(engine)["dashboard_job"] == 0
    report = refresh(engine, similar, [board], groups=groups)
    assert report.keywords == ["software engineer", "software developer"]
    assert counts(engine)["dashboard_job"] == 1


# --- Done when: a failed fetch or a long gap closes no jobs ---------------------------------


def test_a_job_missing_from_a_successful_fetch_closes_and_reopens_when_it_returns(
    engine: Engine,
) -> None:
    board = FakeSource("greenhouse", "acme", "Acme", [posting("1"), posting("2", "Data Analyst")])
    dashboard = make_dashboard(engine, "Data", "data engineer, data analyst")
    refresh(engine, dashboard, [board])

    board.jobs = [posting("1")]
    closed = refresh(engine, dashboard, [board], now=NOW + timedelta(days=1))
    analyst = next(job for job in jobs(engine) if job.title == "Data Analyst")
    assert closed.boards[0].counts.closed == 1
    assert analyst.closed_at == NOW + timedelta(days=1)

    board.jobs = [posting("1"), posting("2", "Data Analyst")]
    reopened = refresh(engine, dashboard, [board], now=NOW + timedelta(days=2))
    assert reopened.boards[0].counts.reopened == 1
    assert all(job.closed_at is None for job in jobs(engine))
    assert counts(engine)["job"] == 2  # reopened, not stored again


def test_a_failed_fetch_closes_nothing(engine: Engine) -> None:
    board = FakeSource("greenhouse", "acme", "Acme", [posting("1")])
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [board])

    board.fail = True
    report = refresh(engine, dashboard, [board], now=NOW + timedelta(days=1))

    assert report.boards[0].counts.close_skipped_reason == "fetch failed"
    assert jobs(engine)[0].closed_at is None


def test_a_week_with_no_refreshes_closes_nothing(engine: Engine) -> None:
    board = FakeSource("greenhouse", "acme", "Acme", [posting("1")])
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [board])

    # The laptop was off for a week; the job is still listed.
    refresh(engine, dashboard, [board], now=NOW + timedelta(days=7))
    assert jobs(engine)[0].closed_at is None


def test_a_week_off_then_every_board_failing_closes_nothing(engine: Engine) -> None:
    board = FakeSource("greenhouse", "acme", "Acme", [posting("1")])
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [board])

    board.fail = True
    refresh(engine, dashboard, [board], now=NOW + timedelta(days=7))

    assert jobs(engine)[0].closed_at is None
    with Session(engine) as session:
        stored = session.get(Dashboard, dashboard)
        assert stored is not None and stored.last_refreshed_at == NOW  # the failed run didn't count


def test_a_job_filtered_out_by_this_dashboard_is_not_closed(engine: Engine) -> None:
    # Closing compares against the board's full listing, not this dashboard's matches.
    board = FakeSource("greenhouse", "acme", "Acme", [posting("1"), posting("2", "Designer")])
    data = make_dashboard(engine, "Data", "data engineer")
    design = make_dashboard(engine, "Design", "designer")
    refresh(engine, data, [board])
    report = refresh(engine, design, [board])

    assert report.boards[0].counts.closed == 0
    assert all(job.closed_at is None for job in jobs(engine))


def test_a_job_stays_open_while_another_board_still_lists_it(engine: Engine) -> None:
    greenhouse = FakeSource("greenhouse", "acme", "Acme", [posting("gh-1")])
    ashby = FakeSource("ashby", "acme", "Acme", [posting("ab-1")])
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [greenhouse, ashby])

    greenhouse.jobs = [posting("gh-other", "Office Manager")]  # dropped from Greenhouse only
    refresh(engine, dashboard, [greenhouse, ashby], now=NOW + timedelta(days=1))

    assert links(engine)["greenhouse:gh-1"].closed_at is not None
    assert links(engine)["ashby:ab-1"].closed_at is None
    assert jobs(engine)[0].closed_at is None


def test_a_broken_job_is_left_out_but_does_not_close_or_block_the_board(engine: Engine) -> None:
    board = FakeSource("greenhouse", "acme", "Acme", [posting("1"), posting("2", "Data Analyst")])
    dashboard = make_dashboard(engine, "Data", "data engineer, data analyst")
    refresh(engine, dashboard, [board])

    broken = {"id": "1", "title": "Data Engineer"}  # no URL: can't be normalized
    board.jobs = [broken, posting("3", "Data Scientist")]
    report = refresh(engine, dashboard, [board], now=NOW + timedelta(days=1))

    assert report.boards[0].result.skipped == 1
    assert report.boards[0].counts.close_skipped_reason is None
    assert links(engine)["greenhouse:1"].closed_at is None  # its id was still listed
    assert links(engine)["greenhouse:2"].closed_at is not None  # the rest of the board closes


def test_a_job_without_a_readable_id_blocks_closing_that_board(engine: Engine) -> None:
    board = FakeSource("greenhouse", "acme", "Acme", [posting("1")])
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [board])

    board.jobs = [{"title": "?"}]  # might be job 1; we can't tell
    report = refresh(engine, dashboard, [board], now=NOW + timedelta(days=1))

    assert "no readable id" in (report.boards[0].counts.close_skipped_reason or "")
    assert jobs(engine)[0].closed_at is None


# --- The run log and failure isolation ------------------------------------------------------


def test_one_source_run_per_board_with_its_counts(engine: Engine) -> None:
    good = FakeSource("greenhouse", "acme", "Acme", [posting("1"), posting("2", "Designer")])
    bad = FakeSource("lever", "broken", "Broken", [])
    bad.fail = True
    dashboard = make_dashboard(engine, "Data", "data engineer")

    report = refresh(engine, dashboard, [bad, good])

    assert report.boards_ok == 1
    with Session(engine) as session:
        runs = {run.board: run for run in session.exec(select(SourceRun)).all()}
    assert runs["broken"].error == "HTTP 503 from lever:broken"
    ok = runs["acme"]
    assert (ok.fetched, ok.matched, ok.new, ok.updated, ok.error) == (2, 1, 1, 0, None)
    assert ok.dashboard_id == dashboard


def test_changed_fields_never_erases_a_value_and_keeps_the_earliest_date() -> None:
    job = Job(
        canonical_key="k",
        title="Data Engineer",
        company="Acme",
        description="x",
        salary_min=100,
        posted_at=NOW,
        first_seen_at=NOW,
    )
    listing = FakeSource("lever", "acme", "Acme", []).normalize(
        RawJob(
            source="lever",
            board="acme",
            company="Acme",
            payload=posting("1", description="x", posted_at=NOW + timedelta(days=3)),
            fetched_at=NOW,
        )
    )
    # salary_min is None in the listing, the date is later: neither changes the job.
    assert changed_fields(job, listing) == {"location": "New York"}


# --- Code-review regressions --------------------------------------------------------------


def test_a_board_that_fails_to_save_does_not_stop_the_others(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.ingest.refresh as refresh_module

    real_save = refresh_module.save_board

    def save_board(
        session: Session, dashboard_id: int, result: Any, now: datetime, **kwargs: Any
    ) -> Any:
        if result.board == "broken":
            raise IntegrityError("INSERT INTO job ... secret job text", {}, Exception("boom"))
        return real_save(session, dashboard_id, result, now, **kwargs)

    monkeypatch.setattr(refresh_module, "save_board", save_board)
    first = FakeSource("greenhouse", "acme", "Acme", [posting("1")])
    broken = FakeSource("greenhouse", "broken", "Broken", [posting("2", "Data Engineer II")])
    after = FakeSource("lever", "acme", "Acme", [posting("9", "Data Engineer III")])
    dashboard = make_dashboard(engine, "Data", "data engineer")

    report = refresh(engine, dashboard, [first, broken, after])

    assert [board.result.error is None for board in report.boards] == [True, False, True]
    error = report.boards[1].result.error or ""
    assert error.startswith("couldn't save: IntegrityError")
    assert "\n" not in error and len(error) < 400  # a short first line, not the SQL dump
    assert counts(engine) == {"job": 2, "job_source_link": 2, "dashboard_job": 2}
    with Session(engine) as session:
        assert len(session.exec(select(SourceRun)).all()) == 3
        stored = session.get(Dashboard, dashboard)
        assert stored is not None and stored.last_refreshed_at == NOW


def test_the_same_board_configured_twice_is_skipped_not_a_crash(engine: Engine) -> None:
    # "stripe" and "Stripe" are two config entries for one board, returning the same ids.
    lower = FakeSource("greenhouse", "stripe", "Stripe", [posting("1")])
    upper = FakeSource("greenhouse", "Stripe", "Stripe", [posting("1")])
    dashboard = make_dashboard(engine, "Data", "data engineer")

    report = refresh(engine, dashboard, [lower, upper])

    assert [board.result.error for board in report.boards] == [None, None]
    assert report.boards[1].counts.duplicate_ids == 1
    assert counts(engine) == {"job": 1, "job_source_link": 1, "dashboard_job": 1}
    with Session(engine) as session:
        run = session.exec(select(SourceRun).where(SourceRun.board == "Stripe")).one()
        assert run.skipped == 1


def test_a_repost_of_a_closed_job_reopens_it_with_the_new_date(engine: Engine) -> None:
    board = FakeSource("greenhouse", "acme", "Acme", [posting("1"), posting("x", "Office Manager")])
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [board])
    board.jobs = [posting("x", "Office Manager")]  # job 1 is taken down
    refresh(engine, dashboard, [board], now=NOW + timedelta(days=30))
    assert jobs(engine)[0].closed_at is not None

    reposted_at = NOW + timedelta(days=60)
    board.jobs = [
        posting("x", "Office Manager"),
        posting("2", description="New team.", posted_at=reposted_at),  # new id, same key
    ]
    refresh(engine, dashboard, [board], now=reposted_at)

    (job,) = jobs(engine)
    assert job.closed_at is None
    assert job.posted_at == reposted_at  # sorts as new, not as the old posting
    assert job.description == "New team."
    assert counts(engine) == {"job": 1, "job_source_link": 2, "dashboard_job": 1}


def test_two_sources_wording_a_job_differently_do_not_flip_flop(engine: Engine) -> None:
    greenhouse = FakeSource(
        "greenhouse",
        "acme",
        "Acme",
        [posting("gh-1", location="Remote (US)", description="Greenhouse text.")],
    )
    lever = FakeSource(
        "lever",
        "acme",
        "Acme",
        [posting("lv-1", location="US Remote", description="Lever text.", salary_min=150000)],
    )
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [greenhouse, lever])
    second = refresh(engine, dashboard, [greenhouse, lever], now=NOW + timedelta(hours=1))

    assert board_counts(second) == [(0, 0), (0, 0)]  # idempotent across sources
    (job,) = jobs(engine)
    # Greenhouse stored it first, so it owns the details; Lever only filled the missing salary.
    assert (job.location, job.description, job.salary_min) == (
        "Remote (US)",
        "Greenhouse text.",
        150000,
    )


def test_the_next_open_source_takes_over_when_the_owner_closes(engine: Engine) -> None:
    greenhouse = FakeSource("greenhouse", "acme", "Acme", [posting("gh-1", description="Old.")])
    lever = FakeSource("lever", "acme", "Acme", [posting("lv-1", description="Lever text.")])
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [greenhouse, lever])

    greenhouse.jobs = [posting("other", "Office Manager")]
    lever.jobs = [posting("lv-1", description="Lever update.")]
    refresh(engine, dashboard, [greenhouse, lever], now=NOW + timedelta(days=1))

    assert jobs(engine)[0].description == "Lever update."


def test_a_blank_description_never_erases_a_known_one(engine: Engine) -> None:
    board = FakeSource("greenhouse", "acme", "Acme", [posting("1", description="Full text.")])
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [board])
    board.jobs = [posting("1", description="")]
    report = refresh(engine, dashboard, [board])

    assert board_counts(report) == [(0, 0)]
    assert jobs(engine)[0].description == "Full text."


# --- Stage 9a2: one fetch per board for every dashboard (FR-8b) ------------------------------


def refresh_all(
    engine: Engine, dashboard_ids: list[int], sources: list[FakeSource], now: datetime = NOW
) -> dict[int, RefreshReport]:
    return refresh_dashboards(engine, dashboard_ids, sources, [], ANYTHING, clock=lambda: now)


def test_several_dashboards_fetch_each_board_once(engine: Engine) -> None:
    acme = FakeSource(
        "greenhouse", "acme", "Acme",
        [posting("1", "Data Engineer"), posting("2", "Platform Engineer"), posting("3", "Chef")],
    )  # fmt: skip
    beta = FakeSource("lever", "beta", "Beta", [posting("4", "Data Platform Engineer")])
    gamma = FakeSource("ashby", "gamma", "Gamma", [posting("5", "Designer")])
    data = make_dashboard(engine, "Data", "data")
    platform = make_dashboard(engine, "Platform", "platform")

    reports = refresh_all(engine, [data, platform], [acme, beta, gamma])

    assert [len(board.queries) for board in (acme, beta, gamma)] == [1, 1, 1]
    # One query with both dashboards' keywords (SmartRecruiters uses it to pick details).
    assert acme.queries[0].keywords == ["data", "platform"]
    assert [b.result.kept for b in reports[data].boards] == [1, 1, 0]
    assert [b.result.kept for b in reports[platform].boards] == [1, 1, 0]
    # Jobs that match no dashboard aren't stored; job 4 matches both: one job, in each once.
    assert counts(engine) == {"job": 3, "job_source_link": 3, "dashboard_job": 4}
    with Session(engine) as session:
        assert len(session.exec(select(SourceRun)).all()) == 6  # one per dashboard and board


def test_refreshing_all_twice_adds_nothing_the_second_time(engine: Engine) -> None:
    acme = FakeSource("greenhouse", "acme", "Acme", [posting("1", "Data Platform Engineer")])
    data = make_dashboard(engine, "Data", "data")
    platform = make_dashboard(engine, "Platform", "platform")
    refresh_all(engine, [data, platform], [acme])
    again = refresh_all(engine, [data, platform], [acme], now=NOW + timedelta(hours=1))
    assert counts(engine) == {"job": 1, "job_source_link": 1, "dashboard_job": 2}
    assert [board_counts(report) for report in again.values()] == [[(0, 0)], [(0, 0)]]


def test_one_fetch_still_closes_a_missing_job_once(engine: Engine) -> None:
    acme = FakeSource("greenhouse", "acme", "Acme", [posting("1"), posting("2", "Data Analyst")])
    data = make_dashboard(engine, "Data", "data")
    other = make_dashboard(engine, "Other", "engineer")
    refresh_all(engine, [data, other], [acme])
    acme.jobs = [posting("1")]
    reports = refresh_all(engine, [data, other], [acme], now=NOW + timedelta(hours=1))
    # The first dashboard's save closes it; the second finds nothing left to close.
    assert [reports[d].boards[0].counts.closed for d in (data, other)] == [1, 0]
    assert [job.closed_at is not None for job in jobs(engine)] == [False, True]


def test_a_failing_board_fails_for_every_dashboard_and_closes_nothing(engine: Engine) -> None:
    acme = FakeSource("greenhouse", "acme", "Acme", [posting("1")])
    data = make_dashboard(engine, "Data", "data")
    other = make_dashboard(engine, "Other", "engineer")
    refresh_all(engine, [data, other], [acme])
    acme.fail = True
    reports = refresh_all(engine, [data, other], [acme], now=NOW + timedelta(days=30))
    assert all(not report.boards[0].result.ok for report in reports.values())
    assert len(acme.queries) == 2  # fetched once per refresh, not once per dashboard
    assert jobs(engine)[0].closed_at is None


def test_an_unknown_dashboard_fails_before_anything_is_fetched(engine: Engine) -> None:
    acme = FakeSource("greenhouse", "acme", "Acme", [posting("1")])
    data = make_dashboard(engine, "Data", "data")
    with pytest.raises(ValueError, match="no dashboard with id 999"):
        refresh_all(engine, [data, 999], [acme])
    assert acme.queries == []


def test_progress_names_the_dashboard(engine: Engine) -> None:
    acme = FakeSource("greenhouse", "acme", "Acme", [posting("1")])
    data = make_dashboard(engine, "Data", "data")
    other = make_dashboard(engine, "Other", "engineer")
    seen: list[tuple[int, str]] = []
    refresh_dashboards(
        engine, [data, other], [acme], [], ANYTHING, clock=lambda: NOW,
        on_board=lambda dashboard_id, outcome: seen.append((dashboard_id, outcome.result.label)),
    )  # fmt: skip
    assert seen == [(data, "greenhouse:acme"), (other, "greenhouse:acme")]

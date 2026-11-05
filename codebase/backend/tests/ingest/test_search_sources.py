"""Search sources in the refresh (Stage 9b, ADR 0026): not run vs failed vs incomplete, call
budgets, since-dates, closing by age, and which link owns a job's details.

FakeSearch stands in for Adzuna/Jooble/The Muse: not a full listing, a fixed board, an optional
call budget it spends one call per "page", and scripted ways to stop.
"""

from datetime import UTC, date, datetime, timedelta
from io import StringIO
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.config import SearchDefaults
from app.ingest.__main__ import print_refresh_summary, print_summary
from app.ingest.call_counts import add_calls, calls_ever, calls_on
from app.ingest.refresh import RefreshReport, refresh_dashboard
from app.ingest.run import collect, process_board
from app.models import SourceRun
from app.sources.base import (
    BudgetSpent,
    FetchIncomplete,
    RawJob,
    SearchQuery,
    SourceError,
    SourceSkipped,
)
from app.sources.budget import CallBudget
from app.sources.search import SearchSource, stop_partway
from tests.ingest.test_refresh import NOW, FakeSource, make_dashboard, posting

ANYTHING = SearchDefaults(max_age_days=None)


class FakeSearch(FakeSource):
    """A search API. Each job is one "page": one budgeted call each. `skip` makes it not run,
    `fail_after` makes the request after that many jobs fail."""

    full_listing = False

    def __init__(
        self,
        jobs: list[dict[str, Any]],
        name: str = "adzuna",
        budget: CallBudget | None = None,
        company: str = "Acme",
    ) -> None:
        super().__init__(name, "us", company, jobs)
        self.budget = budget
        self.search_settings = "country=us"
        self.max_keywords: int | None = None
        self.skip: str | None = None
        self.fail_after: int | None = None
        self.queries: list[SearchQuery] = []

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        self.queries.append(query)
        if self.skip:
            raise SourceSkipped(self.skip)
        raws: list[RawJob] = []
        for job in self.jobs:
            try:
                if self.fail_after is not None and len(raws) == self.fail_after:
                    raise SourceError("HTTP 500 for a later page")
                if self.budget is not None:
                    self.budget.spend()
            except (BudgetSpent, SourceError) as error:
                done = f"{len(raws)} of {len(self.jobs)} pages"
                raise stop_partway(raws, error, bool(raws), done) from None
            raws.append(
                RawJob(
                    source=self.name,
                    board=self.board,
                    company=self.company,
                    payload=job,
                    fetched_at=NOW,
                )
            )
        return raws


def refresh(engine: Engine, dashboard_id: int, sources: list[Any], **kwargs: Any) -> RefreshReport:
    now = kwargs.pop("now", NOW)
    return refresh_dashboard(
        engine,
        dashboard_id,
        sources,
        [],
        kwargs.pop("search", ANYTHING),
        clock=lambda: now,
        **kwargs,
    )


def runs(engine: Engine) -> list[SourceRun]:
    with Session(engine) as session:
        return list(session.exec(select(SourceRun).order_by(SourceRun.id)).all())


def test_a_fake_search_counts_as_a_search_source() -> None:
    assert isinstance(FakeSearch([]), SearchSource)
    assert not isinstance(FakeSource("greenhouse", "acme", "Acme", []), SearchSource)


# --- not run / failed / incomplete ---------------------------------------------------------


def test_a_skipped_source_is_not_run_not_failed() -> None:
    source = FakeSearch([posting("1")])
    source.skip = "no ADZUNA_APP_ID / ADZUNA_APP_KEY in .env"
    result = process_board(source, SearchQuery(keywords=["data"]), ANYTHING, NOW)
    assert result.not_run_reason == "no ADZUNA_APP_ID / ADZUNA_APP_KEY in .env"
    assert result.error is None and not result.ok and result.fetched == 0


def test_an_incomplete_search_keeps_what_it_found() -> None:
    source = FakeSearch([posting("1"), posting("2", "Data Engineer II"), posting("3")])
    source.fail_after = 2
    result = process_board(source, SearchQuery(keywords=["data engineer"]), ANYTHING, NOW)
    assert result.ok and result.fetched == 2 and result.kept == 2
    assert result.incomplete_reason == "stopped after 2 of 3 pages: HTTP 500 for a later page"


def test_a_search_failing_on_its_first_request_is_failed() -> None:
    source = FakeSearch([posting("1")])
    source.fail_after = 0
    result = process_board(source, SearchQuery(keywords=["data"]), ANYTHING, NOW)
    assert result.error == "HTTP 500 for a later page" and result.incomplete_reason is None


def test_an_incomplete_full_listing_is_a_failure() -> None:
    # A partial full listing would close every job it left out.
    class Partial(FakeSource):
        def fetch(self, query: SearchQuery) -> list[RawJob]:
            raise FetchIncomplete(super().fetch(query), "page 2 failed")

    source = Partial("greenhouse", "acme", "Acme", [posting("1")])
    result = process_board(source, SearchQuery(keywords=["data"]), ANYTHING, NOW)
    assert result.error == "incomplete fetch: page 2 failed" and not result.listings


def test_dry_runs_never_spend_a_budget() -> None:
    budgeted = FakeSearch([posting("1")], budget=CallBudget(daily_limit=10))
    unbudgeted = FakeSearch([posting("2", "Data Engineer II")], name="muse")
    report = collect([budgeted, unbudgeted], SearchQuery(keywords=["data"]), ANYTHING, NOW)
    assert budgeted.queries == [] and budgeted.budget and budgeted.budget.made == 0
    assert report.results[0].not_run_reason and "dry run" in report.results[0].not_run_reason
    assert [job.external_id for job in report.jobs] == ["2"]
    out = StringIO()
    print_summary(report, out)
    assert "Boards: 1 ok, 0 failed, 1 not run" in out.getvalue()
    assert "adzuna:us                NOT RUN: dry runs" in out.getvalue()


# --- the run log -----------------------------------------------------------------------------


def test_the_run_log_tells_not_run_failed_and_incomplete_apart(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    skipped = FakeSearch([posting("1")], name="jooble")
    skipped.skip = "no JOOBLE_API_KEY in .env"
    failed = FakeSource("greenhouse", "acme", "Acme", [posting("2")])
    failed.fail = True
    partial = FakeSearch([posting("3", "Data Engineer II"), posting("4", "Data Engineer III")])
    partial.fail_after = 1

    report = refresh(engine, dashboard, [skipped, failed, partial])

    rows = [(r.source, r.error, r.not_run_reason, r.incomplete_reason) for r in runs(engine)]
    assert rows == [  # company boards run first, then search APIs
        ("greenhouse", "HTTP 503 from greenhouse:acme", None, None),
        ("jooble", None, "no JOOBLE_API_KEY in .env", None),
        ("adzuna", None, None, "stopped after 1 of 2 pages: HTTP 500 for a later page"),
    ]
    assert (report.boards_ok, report.boards_not_run) == (1, 1)
    out = StringIO()
    print_refresh_summary(report, out)
    text = out.getvalue()
    assert "Boards: 1 ok, 1 failed, 1 not run" in text
    assert "NOT RUN: no JOOBLE_API_KEY in .env" in text
    assert "(incomplete: stopped after 1 of 2 pages" in text


def test_a_refresh_where_nothing_ran_does_not_count_as_refreshed(engine: Engine) -> None:
    from app.models import Dashboard

    dashboard = make_dashboard(engine, "Data", "data engineer")
    skipped = FakeSearch([posting("1")])
    skipped.skip = "no key"
    refresh(engine, dashboard, [skipped])
    with Session(engine) as session:
        stored = session.get(Dashboard, dashboard)
        assert stored is not None and stored.last_refreshed_at is None


def test_keys_are_scrubbed_from_the_run_log(engine: Engine) -> None:
    class Leaky(FakeSource):
        def fetch(self, query: SearchQuery) -> list[RawJob]:
            raise RuntimeError("bug while calling https://jooble.org/api/k3y-123")

    dashboard = make_dashboard(engine, "Data", "data engineer")
    report = refresh(engine, dashboard, [Leaky("jooble", "all", "", [])], secrets=["k3y-123"])
    (run,) = runs(engine)
    assert run.error and "k3y-123" not in run.error and "/api/***" in run.error
    # ...and from the refresh's own result, which the API returns to the dashboard's toast.
    (outcome,) = report.boards
    assert outcome.result.error and "k3y-123" not in outcome.result.error


# --- call budgets ----------------------------------------------------------------------------


def test_call_counts_add_up_per_source_and_day(session: Session) -> None:
    day = date(2026, 11, 3)
    add_calls(session, "adzuna", day, 3)
    add_calls(session, "adzuna", day, 2)
    add_calls(session, "adzuna", day - timedelta(days=1), 7)
    add_calls(session, "jooble", day, 1)
    add_calls(session, "jooble", day, 0)  # nothing to add: no row change
    session.commit()
    assert calls_on(session, "adzuna", day) == 5
    assert calls_ever(session, "adzuna") == 12
    assert (calls_on(session, "muse", day), calls_ever(session, "muse")) == (0, 0)


def test_the_budget_carries_over_between_refreshes_on_the_same_day(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    jobs = [posting(str(i), f"Data Engineer {i}") for i in range(3)]
    source = FakeSearch(jobs, budget=CallBudget(daily_limit=4))

    first = refresh(engine, dashboard, [source])
    second = refresh(engine, dashboard, [source])

    assert first.boards[0].result.calls == 3 and first.boards[0].result.incomplete_reason is None
    assert second.boards[0].result.calls == 1
    assert second.boards[0].result.incomplete_reason == (
        "stopped after 1 of 3 pages: daily call budget of 4 used up; it resets at midnight UTC"
    )
    with Session(engine) as session:
        assert calls_on(session, "adzuna", NOW.date()) == 4

    third = refresh(engine, dashboard, [source])
    assert third.boards[0].result.not_run_reason == (
        "daily call budget of 4 used up; it resets at midnight UTC"
    )

    next_day = refresh(engine, dashboard, [source], now=NOW + timedelta(days=1))
    assert next_day.boards[0].result.calls == 3


def test_a_lifetime_budget_counts_every_day(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    source = FakeSearch(
        [posting("1"), posting("2", "Data Engineer II")],
        name="jooble",
        budget=CallBudget(daily_limit=10, total_limit=3),
    )
    refresh(engine, dashboard, [source])
    later = refresh(engine, dashboard, [source], now=NOW + timedelta(days=5))
    assert later.boards[0].result.incomplete_reason == (
        "stopped after 1 of 2 pages: lifetime call budget of 3 used up"
    )


def test_calls_are_recorded_even_when_saving_fails(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.ingest.refresh as refresh_module

    def broken_save(*_: Any, **__: Any) -> Any:
        raise RuntimeError("disk full")

    monkeypatch.setattr(refresh_module, "save_board", broken_save)
    dashboard = make_dashboard(engine, "Data", "data engineer")
    source = FakeSearch([posting("1")], budget=CallBudget(daily_limit=10))
    report = refresh(engine, dashboard, [source])
    assert report.boards[0].result.error == "couldn't save: RuntimeError: disk full"
    with Session(engine) as session:
        assert calls_on(session, "adzuna", NOW.date()) == 1


def test_calls_are_counted_by_utc_day(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    late = datetime(2026, 11, 3, 23, 30, tzinfo=UTC)
    source = FakeSearch([posting("1")], budget=CallBudget(daily_limit=10))
    refresh(engine, dashboard, [source], now=late)
    with Session(engine) as session:
        assert calls_on(session, "adzuna", date(2026, 11, 3)) == 1


# --- which link owns a job's details (snippets vs full descriptions) -------------------------

FULL = "The full description from the company's own board. " * 10
SNIPPET = "A 500-character snippet..."


def board_job(**fields: Any) -> FakeSource:
    return FakeSource("greenhouse", "acme", "Acme", [posting("g1", description=FULL, **fields)])


def search_job(name: str = "adzuna", description: str = SNIPPET, **fields: Any) -> FakeSearch:
    return FakeSearch([posting(f"{name}1", description=description, **fields)], name=name)


def only_job(engine: Engine) -> Any:
    from app.models import Job

    with Session(engine) as session:
        (job,) = session.exec(select(Job)).all()
        return job


def updated(report: RefreshReport) -> list[int]:
    return [board.counts.updated for board in report.boards]


def test_a_snippet_never_replaces_a_boards_description(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [board_job()])
    report = refresh(engine, dashboard, [board_job(), search_job(salary_min=90_000)])
    job = only_job(engine)
    assert job.description == FULL
    assert job.salary_min == 90_000  # a snippet source may still fill what's missing
    assert updated(report) == [0, 1]
    assert updated(refresh(engine, dashboard, [board_job(), search_job(salary_min=90_000)])) == [
        0,
        0,
    ]


def test_a_board_arriving_later_takes_over_from_a_snippet(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [search_job()])
    assert only_job(engine).description == SNIPPET

    report = refresh(engine, dashboard, [search_job(), board_job()])
    assert only_job(engine).description == FULL
    assert updated(report) == [0, 1]
    assert updated(refresh(engine, dashboard, [search_job(), board_job()])) == [0, 0]


def test_both_in_one_refresh_with_the_snippet_first(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [search_job(), board_job()])
    assert only_job(engine).description == FULL
    assert updated(refresh(engine, dashboard, [search_job(), board_job()])) == [0, 0]


def test_a_closed_board_link_still_outranks_an_open_snippet(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [board_job(), search_job()])
    closing = FakeSource("greenhouse", "acme", "Acme", [posting("other", "Designer")])
    refresh(engine, dashboard, [closing, search_job(description="A changed snippet")])
    job = only_job(engine)
    assert job.description == FULL and job.closed_at is None  # the Adzuna link is still open


def test_a_snippet_only_job_follows_its_own_snippet(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [search_job()])
    report = refresh(engine, dashboard, [search_job(description="A changed snippet")])
    assert only_job(engine).description == "A changed snippet" and updated(report) == [1]
    assert updated(refresh(engine, dashboard, [search_job(description="A changed snippet")])) == [0]


def test_the_muses_full_text_outranks_a_snippet(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    muse = search_job("muse", description=FULL)
    refresh(engine, dashboard, [search_job(), muse])
    assert only_job(engine).description == FULL
    assert updated(refresh(engine, dashboard, [search_job(), muse])) == [0, 0]


@pytest.mark.parametrize(
    ("rank", "existing", "owns"),
    [
        (0, [], True),  # no links yet
        (0, [(2, False)], True),  # a board after a snippet
        (2, [(0, False)], False),  # a snippet after a board
        (2, [(0, True)], False),  # ...even a closed board
        (0, [(0, False)], False),  # a tie goes to the link that came first
        (0, [(0, True)], True),  # an open board beats a closed one
        (1, [(2, False), (2, True)], True),
    ],
)
def test_owns_on_arrival(rank: int, existing: list[tuple[int, bool]], owns: bool) -> None:
    from app.ingest.store import owns_on_arrival

    assert owns_on_arrival(rank, existing) is owns


def test_the_dashboard_links_to_the_best_open_listing() -> None:
    from app.api.job_queries import primary_url
    from app.models import JobSourceLink

    def link(id_: int, source: str, closed: bool = False) -> JobSourceLink:
        return JobSourceLink(
            id=id_,
            job_id=1,
            source=source,
            board="b",
            external_id=str(id_),
            url=f"https://{source}.example/{id_}",
            first_seen_at=NOW,
            last_seen_at=NOW,
            closed_at=NOW if closed else None,
        )

    assert primary_url([link(1, "adzuna"), link(2, "greenhouse")]) == "https://greenhouse.example/2"
    assert primary_url([link(1, "greenhouse", closed=True), link(2, "adzuna")]) == (
        "https://adzuna.example/2"
    )
    assert primary_url([link(1, "jooble", True), link(2, "lever", True)]) == (
        "https://lever.example/2"
    )
    assert primary_url([]) is None


# --- closing by age (FR-7 b) -----------------------------------------------------------------

MONTH = SearchDefaults(max_age_days=30)


@pytest.mark.parametrize(
    ("max_age", "open_ids", "closed_ids", "seen", "close", "reopen"),
    [
        (30, {"old", "new"}, set(), set(), {"old"}, set()),  # too old closes, seen or not
        (30, set(), {"new"}, {"new"}, set(), {"new"}),  # a fresh job seen again reopens
        (30, set(), {"old"}, {"old"}, set(), set()),  # ...a too-old one doesn't
        (None, {"old"}, set(), set(), set(), set()),  # no max age: never closes
    ],
)
def test_plan_by_age(
    max_age: int | None,
    open_ids: set[str],
    closed_ids: set[str],
    seen: set[str],
    close: set[str],
    reopen: set[str],
) -> None:
    from app.ingest.closing import plan_by_age

    posted = {"old": NOW - timedelta(days=31), "new": NOW - timedelta(days=29)}
    plan = plan_by_age(open_ids, closed_ids, seen, posted, NOW, max_age)
    assert (plan.close, plan.reopen) == (close, reopen)


def test_a_search_job_closes_once_it_is_older_than_max_age(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [search_job()], search=MONTH)  # posted a day before NOW
    soon = refresh(engine, dashboard, [search_job()], search=MONTH, now=NOW + timedelta(days=29))
    assert soon.boards[0].counts.closed == 0 and only_job(engine).closed_at is None

    late = NOW + timedelta(days=31)
    report = refresh(engine, dashboard, [search_job()], search=MONTH, now=late)
    assert report.boards[0].counts.closed == 1 and only_job(engine).closed_at == late
    again = refresh(engine, dashboard, [search_job()], search=MONTH, now=late)
    assert (again.boards[0].counts.closed, again.boards[0].counts.reopened) == (0, 0)


def test_search_jobs_close_by_age_even_when_the_source_does_not_run(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [search_job()], search=MONTH)
    source = search_job()
    source.skip = "no key"
    refresh(engine, dashboard, [source], search=MONTH, now=NOW + timedelta(days=31))
    assert only_job(engine).closed_at is not None


def test_a_board_link_keeps_a_too_old_search_job_open(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [board_job(), search_job()], search=MONTH)
    late = NOW + timedelta(days=40)

    refresh(engine, dashboard, [board_job(), search_job()], search=MONTH, now=late)
    from tests.ingest.test_refresh import links

    stored = links(engine)
    assert stored["adzuna:adzuna1"].closed_at == late
    assert stored["greenhouse:g1"].closed_at is None
    assert only_job(engine).closed_at is None  # still on the company's board

    gone = FakeSource("greenhouse", "acme", "Acme", [posting("other", "Designer")])
    refresh(engine, dashboard, [gone], search=MONTH, now=late + timedelta(days=1))
    assert only_job(engine).closed_at == late + timedelta(days=1)


def test_an_undated_search_job_ages_from_when_it_was_first_seen(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [search_job(posted_at=None)], search=MONTH)
    refresh(
        engine, dashboard, [search_job(posted_at=None)], search=MONTH, now=NOW + timedelta(days=31)
    )
    assert only_job(engine).closed_at is not None


def test_full_listings_still_ignore_age(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [board_job()], search=MONTH)
    refresh(engine, dashboard, [board_job()], search=MONTH, now=NOW + timedelta(days=90))
    assert only_job(engine).closed_at is None


# --- since-dates (FR-8b) ---------------------------------------------------------------------

DAY = timedelta(days=1)


@pytest.mark.parametrize(
    ("last", "last_hash", "max_age", "expected"),
    [
        (None, None, 30, NOW - 30 * DAY),  # first search: the full window
        (NOW - 5 * DAY, "other", 30, NOW - 30 * DAY),  # the search changed: start over
        (NOW - 5 * DAY, "h", 30, NOW - 7 * DAY),  # the last start minus 2 days of overlap
        (NOW - 29 * DAY, "h", 30, NOW - 30 * DAY),  # never further back than the window
        (None, None, None, None),  # no max age: no date limit
        (NOW - 5 * DAY, "h", None, NOW - 7 * DAY),
    ],
)
def test_since_for(
    last: datetime | None, last_hash: str | None, max_age: int | None, expected: datetime | None
) -> None:
    from app.ingest.search_window import since_for

    assert since_for(last, last_hash, "h", NOW, 2, max_age) == expected


def test_the_fingerprint_changes_with_what_decides_the_results() -> None:
    from app.ingest.search_window import search_fingerprint

    query = SearchQuery(keywords=["Data Engineer", "analyst"], exclude_keywords=["senior"])
    base = search_fingerprint(query, MONTH, "country=us")
    same = SearchQuery(keywords=["analyst", "data engineer"], exclude_keywords=["Senior"])
    assert search_fingerprint(same, MONTH, "country=us") == base  # order and case don't count
    dated = query.model_copy(update={"since": NOW})
    assert search_fingerprint(dated, MONTH, "country=us") == base
    changed = [
        search_fingerprint(
            query.model_copy(update={"keywords": ["data engineer"]}), MONTH, "country=us"
        ),
        search_fingerprint(query.model_copy(update={"exclude_keywords": []}), MONTH, "country=us"),
        search_fingerprint(query, SearchDefaults(max_age_days=14), "country=us"),
        search_fingerprint(query, MONTH.model_copy(update={"remote": "only"}), "country=us"),
        search_fingerprint(query, MONTH, "country=gb"),
    ]
    assert base not in changed and len(set(changed)) == len(changed)


def sent_since(source: FakeSearch) -> datetime | None:
    return source.queries[-1].since


def test_the_second_refresh_asks_only_for_what_is_new(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    source = search_job()
    first = refresh(engine, dashboard, [source], search=MONTH)
    assert sent_since(source) == NOW - 30 * DAY and first.boards[0].result.since == NOW - 30 * DAY

    refresh(engine, dashboard, [source], search=MONTH, now=NOW + 3 * DAY)
    assert sent_since(source) == NOW - 2 * DAY  # the first search's start, minus the overlap

    refresh(engine, dashboard, [source], search=MONTH, now=NOW + 4 * DAY, search_overlap_days=0)
    assert sent_since(source) == NOW + 3 * DAY


def test_since_dates_are_per_dashboard(engine: Engine) -> None:
    data = make_dashboard(engine, "Data", "data engineer")
    other = make_dashboard(engine, "Other", "data engineer, analyst")
    source = search_job()
    refresh(engine, data, [source], search=MONTH)
    refresh(engine, other, [source], search=MONTH, now=NOW + DAY)
    assert sent_since(source) == NOW + DAY - 30 * DAY


@pytest.mark.parametrize("outcome", ["failed", "not run", "incomplete", "save failed"])
def test_the_since_date_only_moves_after_a_complete_saved_search(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    source = FakeSearch([posting("1"), posting("2", "Data Engineer II")])
    refresh(engine, dashboard, [source], search=MONTH)  # a complete search at NOW

    if outcome == "failed":
        source.fail_after = 0
    elif outcome == "not run":
        source.skip = "no key"
    elif outcome == "incomplete":
        source.fail_after = 1
    else:
        import app.ingest.refresh as refresh_module

        def broken_save(*_: Any, **__: Any) -> Any:
            raise RuntimeError("disk full")

        monkeypatch.setattr(refresh_module, "save_board", broken_save)
    refresh(engine, dashboard, [source], search=MONTH, now=NOW + 5 * DAY)
    source.fail_after, source.skip = None, None
    monkeypatch.undo()

    refresh(engine, dashboard, [source], search=MONTH, now=NOW + 6 * DAY)
    assert sent_since(source) == NOW - 2 * DAY  # still from the search at NOW


def test_changing_the_keywords_searches_the_full_window_again(engine: Engine) -> None:
    from app.dashboards.service import update_dashboard
    from app.models import Dashboard

    dashboard = make_dashboard(engine, "Data", "data engineer")
    source = search_job()
    refresh(engine, dashboard, [source], search=MONTH)
    with Session(engine) as session:
        stored = session.get(Dashboard, dashboard)
        assert stored is not None
        update_dashboard(session, stored, keywords_input="data engineer, analytics engineer")
    refresh(engine, dashboard, [source], search=MONTH, now=NOW + 3 * DAY)
    assert sent_since(source) == NOW + 3 * DAY - 30 * DAY


def test_boards_get_no_since_date(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    seen: list[SearchQuery] = []

    class Board(FakeSource):
        def fetch(self, query: SearchQuery) -> list[RawJob]:
            seen.append(query)
            return super().fetch(query)

    refresh(engine, dashboard, [Board("greenhouse", "acme", "Acme", [])], search=MONTH)
    assert seen[0].since is None


def test_deleting_a_dashboard_deletes_its_since_dates(engine: Engine) -> None:
    from app.dashboards.service import delete_dashboard
    from app.models import SearchWatermark

    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [search_job()], search=MONTH)
    with Session(engine) as session:
        assert len(session.exec(select(SearchWatermark)).all()) == 1
        delete_dashboard(session, "Data")
        assert session.exec(select(SearchWatermark)).all() == []


def test_typed_keywords_come_before_synonyms(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer, analyst")
    source = search_job()
    report = refresh_dashboard(
        engine,
        dashboard,
        [source],
        [["data engineer", "etl developer"]],
        ANYTHING,
        clock=lambda: NOW,
    )
    assert report.keywords == ["data engineer", "analyst", "etl developer"]


# --- code-review regressions -----------------------------------------------------------------


def test_a_snippet_reposting_a_closed_board_job_reopens_it_but_keeps_the_text(
    engine: Engine,
) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [board_job()])
    gone = FakeSource("greenhouse", "acme", "Acme", [posting("other", "Designer")])
    refresh(engine, dashboard, [gone])
    assert only_job(engine).closed_at is not None

    refresh(engine, dashboard, [search_job()])
    job = only_job(engine)
    assert job.closed_at is None  # still listed on Adzuna
    assert job.description == FULL  # but the board's text stays


def test_the_fingerprint_counts_only_the_keywords_a_source_sends() -> None:
    from app.ingest.search_window import search_fingerprint

    query = SearchQuery(keywords=["a", "b", "c"])
    capped = search_fingerprint(query, MONTH, "s", max_keywords=2)
    more = query.model_copy(update={"keywords": ["a", "b", "c", "d"]})
    assert search_fingerprint(more, MONTH, "s", max_keywords=2) == capped  # d is never sent
    reordered = query.model_copy(update={"keywords": ["c", "a", "b"]})
    assert search_fingerprint(reordered, MONTH, "s", max_keywords=2) != capped  # c now is
    assert search_fingerprint(query, MONTH, "s") != capped  # no cap: all three


def test_a_since_date_that_cant_be_read_fails_only_that_source(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.ingest.refresh as refresh_module

    def locked(*_: Any, **__: Any) -> Any:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(refresh_module, "load_watermark", locked)
    dashboard = make_dashboard(engine, "Data", "data engineer")
    search = search_job()
    report = refresh(engine, dashboard, [search, board_job()])
    assert (
        report.boards[0].result.error == "couldn't read its since-date or call count: RuntimeError"
    )
    assert search.queries == []  # not fetched
    assert report.boards[1].result.ok and report.boards[1].counts.new == 1
    assert [run.error is None for run in runs(engine)] == [True, False]  # the board ran first


def test_a_turned_off_search_source_is_not_run_and_its_jobs_still_age_out(engine: Engine) -> None:
    from app.config import AdzunaConfig
    from app.sources.adzuna import AdzunaSource
    from tests.sources.helpers import scripted_http

    dashboard = make_dashboard(engine, "Data", "data engineer")
    refresh(engine, dashboard, [search_job()], search=MONTH)
    http, seen = scripted_http(lambda _: None)
    off = AdzunaSource(http, AdzunaConfig(enabled=False), "id", "key", None)
    report = refresh(engine, dashboard, [off], search=MONTH, now=NOW + 31 * DAY)
    assert report.boards[0].result.not_run_reason == (
        "turned off in config.yaml (sources.adzuna.enabled)"
    )
    assert seen == [] and only_job(engine).closed_at is not None


@pytest.mark.parametrize(
    ("keyword", "job_types", "sent"),
    [
        ("software engineer", ["internship"], "software engineer intern"),
        ("Software Engineering Internship", ["internship"], "Software Engineering Internship"),
        ("SWE Intern", ["internship"], "SWE Intern"),
        ("software engineer", [], "software engineer"),  # every type: nothing added
        ("software engineer", ["internship", "full-time"], "software engineer"),
        ("software engineer", ["contract"], "software engineer"),
    ],
)
def test_server_query(keyword: str, job_types: list[str], sent: str) -> None:
    from app.sources.search import server_query

    assert server_query(keyword, job_types) == sent


def test_the_refresh_tells_search_sources_the_job_types(engine: Engine) -> None:
    dashboard = make_dashboard(engine, "Data", "data engineer")
    source = search_job()
    refresh(engine, dashboard, [source], search=SearchDefaults(job_types=["internship"]))
    assert source.queries[0].job_types == ["internship"]


def test_the_fingerprint_has_a_version(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.ingest.search_window as window

    query = SearchQuery(keywords=["a"])
    before = window.search_fingerprint(query, MONTH, "s")
    monkeypatch.setattr(window, "FINGERPRINT_VERSION", window.FINGERPRINT_VERSION + 1)
    assert window.search_fingerprint(query, MONTH, "s") != before

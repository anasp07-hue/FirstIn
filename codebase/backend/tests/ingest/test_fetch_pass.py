"""The parallel fetch pass (FR-8b): hosts at once, one board at a time per host, failures kept
to their own host, and every database write and LLM call in the main thread."""

import threading
from contextlib import closing
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

import app.ingest.fetch_pass as fetch_pass
import app.ingest.refresh as refresh_module
from app.ingest.fetch_pass import MAX_FAILURES_IN_A_ROW, fetch_boards
from app.ingest.refresh import refresh_dashboards
from app.models import SourceRun
from app.sources.base import RawJob, SearchQuery, SourceError
from tests.ingest.test_refresh import ANYTHING, NOW, FakeSource, make_dashboard, posting

QUERY = SearchQuery(keywords=["data"])


def board(name: str, token: str, *ids: str) -> FakeSource:
    return FakeSource(name, token, token.title(), [posting(i, f"Data Engineer {i}") for i in ids])


def run_pass(sources: list[Any]) -> list[Any]:
    with closing(fetch_boards(list(enumerate(sources)), QUERY, None, lambda: NOW)) as boards:
        return list(boards)


class MeetingSource(FakeSource):
    """Its fetch waits until `barrier.parties` fetches are running at the same time."""

    def __init__(self, name: str, barrier: threading.Barrier) -> None:
        super().__init__(name, "acme", "Acme", [posting("1")])
        self.barrier = barrier

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        self.barrier.wait()  # raises BrokenBarrierError after the timeout if alone
        return super().fetch(query)


def test_different_hosts_are_fetched_at_the_same_time() -> None:
    barrier = threading.Barrier(2, timeout=5)
    results = run_pass([MeetingSource("greenhouse", barrier), MeetingSource("lever", barrier)])
    assert [result.board.ok for result in results] == [True, True]


class CountingSource(FakeSource):
    """Records how many fetches of its host run at once."""

    running = 0
    most = 0
    lock = threading.Lock()

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        cls = type(self)
        with cls.lock:
            cls.running += 1
            cls.most = max(cls.most, cls.running)
        try:
            threading.Event().wait(0.01)
            return super().fetch(query)
        finally:
            with cls.lock:
                cls.running -= 1


def test_one_host_gets_one_board_at_a_time_in_config_order() -> None:
    sources = [CountingSource("greenhouse", f"b{i}", "B", [posting(str(i))]) for i in range(5)]
    results = run_pass(sources)
    assert CountingSource.most == 1
    assert [result.index for result in results] == [0, 1, 2, 3, 4]


class TransientFailure(FakeSource):
    def fetch(self, query: SearchQuery) -> list[RawJob]:
        self.queries.append(query)
        raise SourceError(f"ReadTimeout for {self.label}", transient=True)


def test_a_host_that_keeps_timing_out_is_skipped_after_a_while() -> None:
    down = [TransientFailure("greenhouse", f"b{i}", "B", []) for i in range(12)]
    results = run_pass([*down, board("lever", "up", "1")])
    assert sum(len(source.queries) for source in down) == MAX_FAILURES_IN_A_ROW
    errors = [result.board.error for result in results if result.board.source == "greenhouse"]
    assert len(errors) == 12 and errors[-1] == "not fetched: greenhouse failed 10 boards in a row"
    assert [result.board.ok for result in results if result.board.source == "lever"] == [True]


def test_boards_that_are_gone_do_not_trip_the_breaker() -> None:
    gone = [board("greenhouse", f"b{i}") for i in range(12)]
    for source in gone:
        source.fail = True  # a plain SourceError, like a 404
    run_pass(gone)
    assert all(len(source.queries) == 1 for source in gone)


def test_a_crashed_worker_fails_only_its_own_remaining_boards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = fetch_pass.read_board

    def buggy(source: Any, fetched: Any) -> Any:
        if source.board == "b1":
            raise ZeroDivisionError("oops")
        return real(source, fetched)

    monkeypatch.setattr(fetch_pass, "read_board", buggy)
    sources = [board("greenhouse", f"b{i}", "1") for i in range(3)] + [board("lever", "x", "2")]
    results = {result.index: result.board for result in run_pass(sources)}
    assert sorted(results) == [0, 1, 2, 3]
    assert results[0].ok and results[3].ok
    for index in (1, 2):
        assert results[index].error == (
            "not fetched: the greenhouse worker stopped (ZeroDivisionError: oops)"
        )


def test_closing_the_pass_stops_the_workers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch_pass, "QUEUE_SIZE", 1)
    monkeypatch.setattr(fetch_pass, "PUT_WAIT_S", 0.01)
    sources = [board("greenhouse", f"b{i}", "1") for i in range(30)]
    with closing(fetch_boards(list(enumerate(sources)), QUERY, None, lambda: NOW)) as boards:
        next(boards)
    for thread in threading.enumerate():
        if thread.name == "fetch-greenhouse":
            thread.join(timeout=5)
            assert not thread.is_alive()
    assert sum(len(source.queries) for source in sources) < 30


# --- in a refresh ----------------------------------------------------------------------------


def test_a_failing_host_does_not_stop_the_others(engine: Engine) -> None:
    down = board("greenhouse", "down", "1")
    down.fail = True
    up = board("lever", "up", "2")
    dashboard = make_dashboard(engine, "Data", "data")
    reports = refresh_dashboards(engine, [dashboard], [down, up], [], ANYTHING, clock=lambda: NOW)
    assert [outcome.result.ok for outcome in reports[dashboard].boards] == [False, True]
    assert reports[dashboard].boards[1].counts.new == 1


def test_saves_and_llm_calls_happen_in_the_main_thread(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads: set[str] = set()
    real_save = refresh_module.save_board

    def save(*args: Any, **kwargs: Any) -> Any:
        threads.add(threading.current_thread().name)
        return real_save(*args, **kwargs)

    def classify(_: Any) -> Any:
        threads.add(threading.current_thread().name)
        return "internship"

    monkeypatch.setattr(refresh_module, "save_board", save)
    sources = [board("greenhouse", "a", "1"), board("lever", "b", "2"), board("ashby", "c", "3")]
    dashboard = make_dashboard(engine, "Data", "data")
    interns = ANYTHING.model_copy(update={"job_types": ["internship"]})
    report = refresh_dashboards(
        engine, [dashboard], sources, [], interns, clock=lambda: NOW, classify=classify
    )[dashboard]
    assert threads == {threading.main_thread().name}
    assert [outcome.result.kept for outcome in report.boards] == [1, 1, 1]
    with Session(engine) as session:
        assert len(session.exec(select(SourceRun)).all()) == 3

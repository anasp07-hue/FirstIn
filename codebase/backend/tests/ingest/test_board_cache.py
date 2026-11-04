"""The session cache of company boards (FR-8b, FR-29): reused inside the window, never trusted
blindly, and never a reason for a refresh to fail."""

import gzip
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import Engine

from app.ingest.board_cache import BoardCache, fetch_or_reuse
from app.ingest.refresh import refresh_dashboard
from app.sources.base import SearchQuery
from app.sources.smartrecruiters import SmartRecruitersSource
from tests.ingest.test_refresh import ANYTHING, NOW, FakeSource, jobs, make_dashboard, posting
from tests.sources.helpers import load_fixture, smartrecruiters_http

QUERY = SearchQuery(keywords=["data"])
MINUTE = timedelta(minutes=1)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def make_cache(tmp_path: Path, clock: Clock, minutes: int = 60) -> BoardCache:
    return BoardCache(tmp_path, timedelta(minutes=minutes), clock)


def acme(*ids: str) -> FakeSource:
    jobs = [posting(id_, f"Data Engineer {id_}") for id_ in ids]  # own titles: separate jobs
    return FakeSource("greenhouse", "acme", "Acme", jobs)


def test_a_fresh_board_is_reused_and_an_old_one_fetched_again(tmp_path: Path) -> None:
    clock, source = Clock(), acme("1", "2")
    cache = make_cache(tmp_path, clock)
    fetched, cached_at = fetch_or_reuse(source, QUERY, cache, clock())
    assert cached_at is None and len(fetched.raws) == 2 and len(source.queries) == 1

    clock.now = NOW + 59 * MINUTE
    fetched, cached_at = fetch_or_reuse(source, QUERY, cache, clock())
    assert cached_at == NOW and len(fetched.raws) == 2 and len(source.queries) == 1
    assert fetched.raws[0].payload["id"] == "1"  # the API's object, as it came

    clock.now = NOW + 61 * MINUTE
    _, cached_at = fetch_or_reuse(source, QUERY, cache, clock())
    assert cached_at is None and len(source.queries) == 2


def test_a_reuse_window_of_zero_always_fetches(tmp_path: Path) -> None:
    clock, source = Clock(), acme("1")
    cache = make_cache(tmp_path, clock, minutes=0)
    for _ in range(2):
        fetch_or_reuse(source, QUERY, cache, clock())
    assert len(source.queries) == 2


def test_a_failed_fetch_is_not_cached(tmp_path: Path) -> None:
    clock, source = Clock(), acme("1")
    cache = make_cache(tmp_path, clock)
    source.fail = True
    fetched, _ = fetch_or_reuse(source, QUERY, cache, clock())
    assert fetched.error and not cache.path(source).exists()
    source.fail = False
    fetch_or_reuse(source, QUERY, cache, clock())
    assert len(source.queries) == 2


def test_a_source_that_is_not_a_full_listing_is_never_cached(tmp_path: Path) -> None:
    clock, source = Clock(), acme("1")
    source.full_listing = False  # type: ignore[misc]  # like a search API
    cache = make_cache(tmp_path, clock)
    for _ in range(2):
        fetch_or_reuse(source, QUERY, cache, clock())
    assert len(source.queries) == 2 and not cache.path(source).exists()


def test_a_broken_file_is_a_miss_and_is_deleted(tmp_path: Path) -> None:
    clock, source = Clock(), acme("1")
    cache = make_cache(tmp_path, clock)
    path = cache.path(source)
    for garbage in (b"not gzip", gzip.compress(b"{not json"), gzip.compress(b'{"format": 1}')):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(garbage)
        assert cache.load(source, QUERY) is None
        assert not path.exists()


def test_another_boards_file_is_never_read_as_this_one(tmp_path: Path) -> None:
    clock = Clock()
    cache = make_cache(tmp_path, clock)
    other, source = FakeSource("greenhouse", "other", "Other", [posting("9")]), acme("1")
    fetch_or_reuse(other, QUERY, cache, clock())
    cache.path(source).parent.mkdir(parents=True, exist_ok=True)
    cache.path(source).write_bytes(cache.path(other).read_bytes())
    assert cache.load(source, QUERY) is None


def test_tokens_that_differ_only_in_case_get_their_own_files(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, Clock())
    lower, upper = acme(), FakeSource("greenhouse", "ACME", "Acme", [])
    assert cache.path(lower) != cache.path(upper)
    assert (
        cache.path(FakeSource("greenhouse", "../../etc", "x", [])).parent
        == cache.path(lower).parent
    )


def test_clear_deletes_every_cached_board(tmp_path: Path) -> None:
    clock, source = Clock(), acme("1")
    cache = make_cache(tmp_path, clock)
    fetch_or_reuse(source, QUERY, cache, clock())
    cache.clear()
    assert cache.load(source, QUERY) is None


# --- in a refresh ----------------------------------------------------------------------------


def test_a_second_refresh_inside_the_window_makes_no_board_requests(
    engine: Engine, tmp_path: Path
) -> None:
    clock, source = Clock(), acme("1")
    cache = make_cache(tmp_path, clock)
    dashboard = make_dashboard(engine, "Data", "data")
    refresh_dashboard(engine, dashboard, [source], [], ANYTHING, clock=clock, cache=cache)
    clock.now = NOW + 10 * MINUTE
    report = refresh_dashboard(engine, dashboard, [source], [], ANYTHING, clock=clock, cache=cache)
    assert len(source.queries) == 1
    assert report.boards[0].result.cached_at == NOW and report.boards[0].result.ok


def test_a_job_missing_from_a_cached_listing_still_closes(engine: Engine, tmp_path: Path) -> None:
    clock, source = Clock(), acme("1", "2")
    cache = make_cache(tmp_path, clock)
    dashboard = make_dashboard(engine, "Data", "data")
    refresh_dashboard(engine, dashboard, [source], [], ANYTHING, clock=clock)  # no cache
    clock.now = NOW + 5 * MINUTE
    later = acme("1")
    cache.save(later, later.fetch(QUERY), clock())  # the board as fetched 5 minutes later
    clock.now = NOW + 10 * MINUTE
    report = refresh_dashboard(engine, dashboard, [source], [], ANYTHING, clock=clock, cache=cache)
    assert report.boards[0].counts.closed == 1  # a cached full listing is still a full listing
    assert len(source.queries) == 1
    assert [job.closed_at is not None for job in jobs(engine)] == [False, True]


# --- SmartRecruiters: reuse only a fetch that has every detail this query wants ---------------

SR = load_fixture("smartrecruiters.json")


def test_smartrecruiters_reuses_a_fetch_that_covers_the_query(tmp_path: Path) -> None:
    http, requests = smartrecruiters_http(SR["postings"]["content"], SR["details"])
    source = SmartRecruitersSource(http, "acme", "Acme")
    clock = Clock()
    cache = make_cache(tmp_path, clock)
    fetch_or_reuse(source, SearchQuery(keywords=["engineer"]), cache, clock())
    sent = len(requests)

    # Narrower: every backend engineer was fetched in full already.
    _, cached_at = fetch_or_reuse(source, SearchQuery(keywords=["backend"]), cache, clock())
    assert cached_at == NOW and len(requests) == sent

    # Wider: "Social Media Manager" was only listed, so it has to be fetched.
    _, cached_at = fetch_or_reuse(source, SearchQuery(keywords=["manager"]), cache, clock())
    assert cached_at is None and len(requests) > sent


# --- code-review fixes ------------------------------------------------------------------------


def test_files_of_the_wrong_shape_are_misses_too(tmp_path: Path) -> None:
    clock, source = Clock(), acme("1")
    cache = make_cache(tmp_path, clock)
    path = cache.path(source)
    path.parent.mkdir(parents=True, exist_ok=True)
    naive = (
        '{"format": 1, "source": "greenhouse", "board": "acme",'
        ' "fetched_at": "2026-09-27T12:00:00", "raws": []}'
    )
    for body in ("[]", naive):  # a list; a date without a timezone
        path.write_bytes(gzip.compress(body.encode()))
        assert cache.load(source, QUERY) is None and not path.exists()


def test_a_reuse_window_of_zero_writes_nothing(tmp_path: Path) -> None:
    clock, source = Clock(), acme("1")
    cache = make_cache(tmp_path, clock, minutes=0)
    fetch_or_reuse(source, QUERY, cache, clock())
    assert not cache.path(source).exists()


def test_an_empty_listing_is_not_cached(tmp_path: Path) -> None:
    clock, source = Clock(), acme()
    cache = make_cache(tmp_path, clock)
    fetch_or_reuse(source, QUERY, cache, clock())
    assert not cache.path(source).exists()


def test_a_host_that_is_down_still_serves_boards_from_the_cache(tmp_path: Path) -> None:
    clock, source = Clock(), acme("1")
    cache = make_cache(tmp_path, clock)
    fetch_or_reuse(source, QUERY, cache, clock())
    fetched, cached_at = fetch_or_reuse(source, QUERY, cache, clock(), "host is down")
    assert cached_at == NOW and len(fetched.raws) == 1 and len(source.queries) == 1
    other = acme("2")
    other.board = "other"
    fetched, _ = fetch_or_reuse(other, QUERY, cache, clock(), "host is down")
    assert fetched.error == "host is down" and other.queries == []


def sr_summaries(*titles: str) -> list[dict[str, object]]:
    return [
        {"id": f"{i}", "name": title, "releasedDate": f"2026-10-{10 + i:02d}T00:00:00Z"}
        for i, title in enumerate(titles)
    ]


def test_smartrecruiters_caps_details_per_dashboard(tmp_path: Path) -> None:
    summaries = sr_summaries("Data Engineer A", "Data Engineer B", "Data Engineer C", "Analyst X")
    details = {s["id"]: {**s, "postingUrl": "https://x.example/j"} for s in summaries}
    http, requests = smartrecruiters_http(summaries, details)  # type: ignore[arg-type]
    source = SmartRecruitersSource(http, "acme", "Acme", max_details=1)
    together = SearchQuery(
        keywords=["data engineer", "analyst"], keyword_sets=[["data engineer"], ["analyst"]]
    )
    raws = source.fetch(together)
    full = {raw.payload["id"] for raw in raws if not raw.listed_only}
    assert full == {"2", "3"}  # the newest data engineer, and the analyst: one each
    clock = Clock()
    cache = make_cache(tmp_path, clock)
    cache.save(source, raws, clock())
    sent = len(requests)
    # A capped fetch serves the same query again, and each dashboard's own query.
    for query in (together, SearchQuery(keywords=["analyst"])):
        assert cache.load(source, query) is not None
    assert len(requests) == sent

"""Fetch every company board in parallel, one worker thread per API host (spec FR-8b).

Each host (Greenhouse, Lever, Ashby, ...) still gets at most one request per second (PoliteHttp,
whatever the number of threads), so the hosts don't slow each other down: a pass takes about as
long as the host with the most boards, not the sum of all of them.

    worker per host:  for each of its boards: cache or fetch, then read (ids + normalize)
                      -> a bounded queue ->
    main thread:      takes boards as they arrive; filters and saves them (app/ingest/refresh.py)

This is the *producer-consumer* pattern. The workers only do network and pure work; the LLM and
every database write stay in the main thread (SQLite has one writer). The queue is *bounded*:
when the main thread falls behind (asking the LLM for job types takes seconds a job), the
workers wait instead of piling hundreds of boards' jobs up in memory. That's *backpressure*.

Threads, not asyncio: every adapter and PoliteHttp are synchronous httpx, and the threads spend
their time waiting on the network, where Python's GIL is released (ADR 0027).

Failures stay where they happen:
- a board's fetch failing is that board's error, as before;
- a host failing `MAX_FAILURES_IN_A_ROW` boards in a row with timeouts or server errors is
  treated as down (a *circuit breaker*): its remaining boards fail at once instead of each
  waiting out its retries, unless the cache has them fresh. 404s don't count: they're one
  board's problem, not the host's;
- a worker that crashes (a bug) fails only its own remaining boards.
A failed board is never a full listing, so nothing closes for it (FR-7).
"""

import logging
import queue
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime

from app.ingest.board_cache import BoardCache, fetch_or_reuse
from app.ingest.run import BoardResult, read_board
from app.sources.base import JobSource, SearchQuery

log = logging.getLogger(__name__)

QUEUE_SIZE = 50  # boards waiting for the main thread; a large board's jobs are a few MB
MAX_FAILURES_IN_A_ROW = 10
PUT_WAIT_S = 0.5  # how often a waiting worker checks whether the pass was stopped


@dataclass
class FetchedBoard:
    index: int  # the board's position in the sources, to report boards in config order
    board: BoardResult  # read (ids + normalized jobs), not yet filtered for any dashboard
    started_at: datetime  # when its fetch (or cache read) started


@dataclass
class _HostDone:
    host: str
    crash: str | None  # the worker's unexpected error, if it stopped early


Outbox = queue.Queue[FetchedBoard | _HostDone]


def fetch_boards(
    sources: Sequence[tuple[int, JobSource]],
    query: SearchQuery,
    cache: BoardCache | None,
    clock: Callable[[], datetime],
) -> Iterator[FetchedBoard]:
    """Every board in `sources` ((index, source) pairs), read, in the order they finish.

    Use it in a `with contextlib.closing(...)` block: closing the generator stops the workers
    (they finish the request they're on), also when the loop over it raises.
    """
    hosts: dict[str, list[tuple[int, JobSource]]] = {}
    for index, source in sources:
        # One adapter talks to one API host, so its name stands for the host.
        hosts.setdefault(source.name, []).append((index, source))
    out: Outbox = queue.Queue(maxsize=QUEUE_SIZE)
    stop = threading.Event()
    for host, boards in hosts.items():
        thread = threading.Thread(
            target=_work,
            args=(host, boards, query, cache, clock, out, stop),
            name=f"fetch-{host}",
            daemon=True,  # Ctrl-C ends the program without waiting for a slow request
        )
        thread.start()

    delivered: set[int] = set()
    running = len(hosts)
    try:
        while running:
            item = out.get()
            if isinstance(item, FetchedBoard):
                delivered.add(item.index)
                yield item
                continue
            running -= 1
            if item.crash is not None:
                reason = f"not fetched: the {item.host} worker stopped ({item.crash})"
                for index, source in hosts[item.host]:
                    if index not in delivered:
                        delivered.add(index)
                        yield FetchedBoard(index, _failed(source, reason), clock())
    finally:
        stop.set()


def _work(
    host: str,
    boards: list[tuple[int, JobSource]],
    query: SearchQuery,
    cache: BoardCache | None,
    clock: Callable[[], datetime],
    out: Outbox,
    stop: threading.Event,
) -> None:
    """One host's worker: its boards one after another, each handed to the main thread."""
    crash: str | None = None
    try:
        failures = 0  # transient failures in a row
        for index, source in boards:
            if stop.is_set():
                return
            started_at = clock()
            down = failures >= MAX_FAILURES_IN_A_ROW
            # A host that's down still serves the boards the cache has fresh.
            reason = f"not fetched: {host} failed {failures} boards in a row" if down else None
            fetched, cached_at = fetch_or_reuse(source, query, cache, started_at, reason)
            if not down:
                failures = failures + 1 if fetched.transient else 0
                if failures == MAX_FAILURES_IN_A_ROW:
                    log.warning("%s failed %d boards in a row; skipping the rest", host, failures)
            board = read_board(source, fetched)
            board.cached_at = cached_at
            if not _put(out, FetchedBoard(index, board, started_at), stop):
                return
    except Exception as error:  # a bug here must cost only this host's boards
        log.exception("the %s worker stopped", host)
        crash = f"{type(error).__name__}: {error}"
    finally:
        _put(out, _HostDone(host, crash), stop)


def _put(
    out: Outbox,
    item: FetchedBoard | _HostDone,
    stop: threading.Event,
) -> bool:
    """Wait for room in the queue; False if the pass was stopped meanwhile."""
    while not stop.is_set():
        try:
            out.put(item, timeout=PUT_WAIT_S)
            return True
        except queue.Full:
            continue
    return False


def _failed(source: JobSource, reason: str) -> BoardResult:
    return BoardResult(
        label=source.label,
        source=source.name,
        board=source.board,
        full_listing=source.full_listing,
        error=reason,
    )

"""The session cache of company boards' raw jobs (spec FR-8b, FR-29).

A company board has no date filter, so every refresh downloads all of it. When a board was
fetched successfully less than `sources.board_reuse_minutes` ago, its jobs are read from here
instead, so a "Refresh" right after another (or one dashboard right after "refresh all") makes no
requests. A *reuse window* like this trades freshness for cost: the jobs can be up to an hour old.

    data/cache/boards/<source>/<board>-<hash>.json.gz   one file per board, replaced on each fetch

Each file holds the board's `RawJob` list (every API job object untouched, so normalize can run
on it again) and when it was fetched. Only complete fetches of full listings are written: a
failed, partial or skipped fetch never is, and search APIs never are (their requests carry keys
and since-dates). A full listing read from here is still a full listing, so jobs missing from it
close as usual (FR-7).

Anything wrong with a file (unreadable, not gzip, not the shape below, another board's) makes it
a *miss*: it's deleted and the board is fetched. A cache must never be the reason a refresh fails.
Stage 10 calls `clear()` when a new session starts (FR-30).
"""

import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.config import AppConfig
from app.ingest.run import Fetched, fetch_raws
from app.sources.base import JobSource, PrefilteredSource, RawJob, SearchQuery, SkippableSource

log = logging.getLogger(__name__)

FORMAT = 1  # bump when the file's shape changes; older files are then misses
UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._-]")


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class CachedBoard:
    raws: list[RawJob]
    fetched_at: datetime


class BoardCache:
    """Reads and writes the cache. Safe to share between threads: each board has its own file,
    and a file is replaced in one step (`os.replace`), so a reader never sees half of one."""

    def __init__(
        self, root: Path, reuse: timedelta, clock: Callable[[], datetime] = utc_now
    ) -> None:
        self.folder = root / "boards"
        self.reuse = reuse
        self._clock = clock

    def path(self, source: JobSource) -> Path:
        """The board's file. The hash keeps "Acme" and "acme" apart on a case-insensitive disk
        and makes any token a safe file name."""
        digest = hashlib.sha256(f"{source.name}:{source.board}".encode()).hexdigest()[:8]
        name = UNSAFE_CHARS.sub("_", source.board)[:80]
        return self.folder / UNSAFE_CHARS.sub("_", source.name) / f"{name}-{digest}.json.gz"

    @property
    def enabled(self) -> bool:
        return self.reuse > timedelta(0)

    def load(self, source: JobSource, query: SearchQuery) -> CachedBoard | None:
        """The board's cached jobs if they're fresh and serve `query`; None means fetch it.
        Never raises."""
        if not self.enabled:
            return None
        path = self.path(source)
        try:
            with gzip.open(path, "rt", encoding="utf-8") as file:
                data = json.load(file)
            if data["format"] != FORMAT or (data["source"], data["board"]) != (
                source.name,
                source.board,
            ):
                raise ValueError("another format or board")
            fetched_at = datetime.fromisoformat(data["fetched_at"])
            age = self._clock() - fetched_at  # TypeError if the date has no timezone
            if not timedelta(0) <= age < self.reuse:
                return None
            raws = [RawJob.model_validate(raw) for raw in data["raws"]]
            if isinstance(source, PrefilteredSource) and not source.covers(raws, query):
                return None
            return CachedBoard(raws, fetched_at)
        except FileNotFoundError:
            return None
        except Exception as error:  # anything wrong with the file is a miss, never a failure
            log.warning("ignoring the cached %s: %s", source.label, type(error).__name__)
            with suppress(OSError):
                path.unlink(missing_ok=True)
            return None

    def save(self, source: JobSource, raws: list[RawJob], fetched_at: datetime) -> None:
        """Write the board's jobs (unless the cache is off). A failure is logged, never raised:
        the fetch still counts."""
        if not self.enabled:
            return
        path = self.path(source)
        data = {
            "format": FORMAT,
            "source": source.name,
            "board": source.board,
            "fetched_at": fetched_at.isoformat(),
            "raws": [raw.model_dump(mode="json") for raw in raws],
        }
        temp: Path | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Written next to its final name, then renamed over it: a rename is atomic.
            with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as file:
                temp = Path(file.name)
                with gzip.GzipFile(fileobj=file, mode="wb") as zipped:
                    zipped.write(json.dumps(data).encode("utf-8"))
            os.replace(temp, path)
        except OSError as error:
            log.warning("couldn't cache %s: %s", source.label, error)
            if temp is not None:
                temp.unlink(missing_ok=True)

    def clear(self) -> None:
        """Delete every cached board (Stage 10: at the start of each session, FR-30)."""
        shutil.rmtree(self.folder, ignore_errors=True)


def board_cache(config: AppConfig) -> BoardCache:
    """The cache in `cache_path`, reused for `sources.board_reuse_minutes`."""
    return BoardCache(config.cache_path, timedelta(minutes=config.sources.board_reuse_minutes))


def fetch_or_reuse(
    source: JobSource,
    query: SearchQuery,
    cache: BoardCache | None,
    now: datetime,
    offline_reason: str | None = None,
) -> tuple[Fetched, datetime | None]:
    """The board's jobs from the cache if it has them fresh, else from a fetch (cached if it was
    a complete full listing with jobs in it). Returns them and, for a cache hit, when they were
    fetched. With `offline_reason` (its host is down, app/ingest/fetch_pass.py), a cache miss
    fails with that reason instead of fetching.

    An empty listing isn't cached: an API glitch that returns no jobs would otherwise hide the
    board's jobs for the whole reuse window (closing already distrusts it, app/ingest/closing.py).
    """
    if isinstance(source, SkippableSource) and (reason := source.skip_reason(query)):
        return Fetched(not_run_reason=reason), None  # before the cache, which would run it
    hit = cache.load(source, query) if cache is not None and source.full_listing else None
    if hit is not None:
        return Fetched(raws=hit.raws), hit.fetched_at
    if offline_reason is not None:
        return Fetched(error=offline_reason), None
    fetched = fetch_raws(source, query)
    complete = not (fetched.error or fetched.not_run_reason or fetched.incomplete_reason)
    if cache is not None and source.full_listing and complete and fetched.raws:
        cache.save(source, fetched.raws, now)
    return fetched, None

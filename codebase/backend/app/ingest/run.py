"""Run every source, keeping one broken company from breaking the run (FR-8).

Failures are isolated at two levels:
- per board: a fetch that fails (404 for a mistyped token, a server down, even a bug in an
  adapter) is recorded on that board's result and the loop moves on;
- per job: one malformed job is counted as skipped, and the rest of that company's jobs are kept.
"""

import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from app.config import CompanyBoards, SearchDefaults
from app.ingest.filters import reject_reason
from app.sources.ashby import AshbySource
from app.sources.base import Job, JobSource, SearchQuery, SourceError
from app.sources.greenhouse import GreenhouseSource
from app.sources.http import PoliteHttp
from app.sources.lever import LeverSource

log = logging.getLogger(__name__)


@dataclass
class BoardResult:
    """How one board did. Stage 3 stores these as the per-source run log."""

    label: str  # e.g. "greenhouse:stripe"
    fetched: int = 0
    kept: int = 0  # matched a keyword and the search defaults
    skipped: int = 0  # couldn't be normalized
    error: str | None = None


@dataclass
class IngestReport:
    jobs: list[Job]  # newest posted first; jobs without a date last
    results: list[BoardResult]
    rejected: Counter[str] = field(default_factory=Counter)  # reason -> number of jobs

    @property
    def boards_ok(self) -> int:
        return sum(1 for result in self.results if result.error is None)


def build_sources(companies: CompanyBoards, http: PoliteHttp) -> list[JobSource]:
    """One adapter per (ATS, company) in the config."""
    sources: list[JobSource] = []
    sources += [GreenhouseSource(http, token, name) for token, name in companies.greenhouse.items()]
    sources += [LeverSource(http, token, name) for token, name in companies.lever.items()]
    sources += [AshbySource(http, token, name) for token, name in companies.ashby.items()]
    return sources


def collect(
    sources: list[JobSource],
    query: SearchQuery,
    search: SearchDefaults,
    now: datetime,
    on_result: Callable[[BoardResult], None] | None = None,
) -> IngestReport:
    """Fetch, normalize and filter every source. `on_result` is called after each board, so the
    CLI can show progress."""
    jobs: list[Job] = []
    results: list[BoardResult] = []
    rejected: Counter[str] = Counter()

    for source in sources:
        result = BoardResult(label=source.label)
        try:
            raws = source.fetch(query)
        except SourceError as error:
            result.error = str(error)
            raws = []
        except Exception as error:  # a bug in one adapter must not stop the others
            log.exception("unexpected error fetching %s", source.label)
            result.error = f"unexpected {type(error).__name__}: {error}"
            raws = []

        result.fetched = len(raws)
        for raw in raws:
            try:
                job = source.normalize(raw)
            except Exception as error:  # a malformed job (or adapter bug) skips only this job
                log.warning(
                    "skipped a job from %s: %s: %s", source.label, type(error).__name__, error
                )
                result.skipped += 1
                continue
            reason = reject_reason(job, query.keywords, search, now)
            if reason:
                rejected[reason] += 1
            else:
                jobs.append(job)
                result.kept += 1

        results.append(result)
        if on_result:
            on_result(result)

    # Newest first; jobs without a date sort last.
    jobs.sort(key=lambda job: (job.posted_at is not None, job.posted_at or now), reverse=True)
    return IngestReport(jobs=jobs, results=results, rejected=rejected)

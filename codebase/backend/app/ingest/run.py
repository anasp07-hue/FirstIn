"""Run every source, keeping one broken company from breaking the run (FR-8).

Failures are isolated at two levels:
- per board: a fetch that fails (404 for a mistyped token, a server down, even a bug in an
  adapter) is recorded on that board's result and the loop moves on;
- per job: one malformed job is counted as skipped, and the rest of that company's jobs are kept.

One board goes through three steps, none of which touches the database:

    fetch_raws    the network (in a worker thread during a refresh, app/ingest/fetch_pass.py)
    read_board    ids + normalize, once per board
    filter_board  keywords and search defaults, once per dashboard (may ask the LLM for job types)

`process_board` does all three for one query. The dry run (`collect`) and search sources use it;
company boards in a refresh share one fetch and read between dashboards (app/ingest/refresh.py).
"""

import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime

from app.config import CompanyBoards, SearchDefaults, SourcesConfig
from app.ingest.filters import JOB_TYPE_REASON, reject_reason
from app.sources.adzuna import AdzunaSource
from app.sources.ashby import AshbySource
from app.sources.base import (
    FetchIncomplete,
    JobSource,
    Listing,
    RawJob,
    SearchQuery,
    SourceError,
    SourceSkipped,
)
from app.sources.board_urls import configured_boards
from app.sources.budget import CallBudget
from app.sources.greenhouse import GreenhouseSource
from app.sources.himalayas import HimalayasSource
from app.sources.hn import HackerNewsSource
from app.sources.http import PoliteHttp
from app.sources.job_type import JobType
from app.sources.jooble import JoobleSource
from app.sources.keys import SourceKeys
from app.sources.lever import LeverSource
from app.sources.muse import MuseSource
from app.sources.remoteok import RemoteOKSource
from app.sources.search import SearchSource
from app.sources.simplify import SimplifySource
from app.sources.smartrecruiters import SmartRecruitersSource
from app.sources.workable import WorkableSource

log = logging.getLogger(__name__)

DRY_RUN_REASON = "dry runs don't spend API call budgets; refresh a dashboard to search it"
# A listing -> its job type, for listings the rules left undecided (app/ingest/job_type_llm.py).
Classify = Callable[[Listing], JobType | None]


@dataclass
class BoardResult:
    """What one board returned and how it went. The refresh stores the counts as a SourceRun."""

    label: str  # e.g. "greenhouse:stripe"
    source: str = ""
    board: str = ""
    full_listing: bool = False
    fetched: int = 0
    skipped: int = 0  # couldn't be normalized, so not stored
    listed_only: int = 0  # only their id was fetched (RawJob.listed_only), so not stored
    error: str | None = None  # the fetch failed; nothing else in this result is meaningful
    # The source didn't run, on purpose (no API key, call budget used up, nothing configured,
    # a dry run). Not a failure: the run log shows it as "not run".
    not_run_reason: str | None = None
    # A search source stopped partway (budget, or a later request failed). What it found is kept,
    # but its since-date doesn't move, so the next refresh searches those dates again.
    incomplete_reason: str | None = None
    since: datetime | None = None  # the since-date sent to a search source (for display)
    cached_at: datetime | None = None  # read from the session cache; fetched then (for display)
    calls: int = 0  # requests counted against the source's budget (budgeted sources only)
    listings: list[Listing] = field(default_factory=list)  # every job that normalized
    matched: list[Listing] = field(default_factory=list)  # the ones that passed the filters
    # The id of every fetched job, including skipped ones (read with source.external_id), so
    # a job whose other fields are broken still counts as "still listed" and isn't closed.
    seen_ids: set[str] = field(default_factory=set)
    unknown_ids: int = 0  # fetched jobs whose id couldn't even be read
    rejected: Counter[str] = field(default_factory=Counter)  # reason -> number of jobs

    @property
    def kept(self) -> int:
        return len(self.matched)

    @property
    def ok(self) -> bool:
        """It ran and didn't fail (it may still be incomplete)."""
        return self.error is None and self.not_run_reason is None


@dataclass
class IngestReport:
    jobs: list[Listing]  # newest posted first; jobs without a date last
    results: list[BoardResult]
    rejected: Counter[str] = field(default_factory=Counter)  # reason -> number of jobs

    @property
    def boards_ok(self) -> int:
        return sum(1 for result in self.results if result.ok)

    @property
    def boards_not_run(self) -> int:
        return sum(1 for result in self.results if result.not_run_reason is not None)


def build_sources(
    companies: CompanyBoards,
    http: PoliteHttp,
    settings: SourcesConfig | None = None,
    keys: SourceKeys | None = None,
    max_age_days: int | None = None,
) -> list[JobSource]:
    """One adapter per (ATS, company) in the config, then the search APIs, feeds and lists.

    Every search API is built, even one turned off in config or without its key: its fetch says
    "not run" and why, so the run log shows it, and the jobs it already stored still close by age
    (that happens when its results are saved, app/ingest/store.py). Pass the same keys to
    PoliteHttp(secrets=keys.secrets()) so they're scrubbed from errors. `max_age_days`
    (search.max_age_days) lets SmartRecruiters stop paging at that age (ADR 0033).
    """
    settings = settings or SourcesConfig()
    keys = keys or SourceKeys()
    sources: list[JobSource] = []
    sources += [GreenhouseSource(http, token, name) for token, name in companies.greenhouse.items()]
    sources += [LeverSource(http, token, name) for token, name in companies.lever.items()]
    sources += [AshbySource(http, token, name) for token, name in companies.ashby.items()]
    sources += [
        SmartRecruitersSource(
            http, token, name, settings.smartrecruiters_max_details, max_age_days=max_age_days
        )
        for token, name in companies.smartrecruiters.items()
    ]
    sources += [WorkableSource(http, token, name) for token, name in companies.workable.items()]
    adzuna, jooble = settings.adzuna, settings.jooble
    sources += [
        AdzunaSource(
            http,
            adzuna,
            keys.adzuna_app_id,
            keys.adzuna_app_key,
            CallBudget(daily_limit=adzuna.daily_calls),
        ),
        JoobleSource(
            http,
            jooble,
            keys.jooble_api_key,
            CallBudget(daily_limit=jooble.daily_calls, total_limit=jooble.total_calls),
        ),
        MuseSource(http, settings.muse, keys.muse_api_key),
        HimalayasSource(http, settings.himalayas, keys.himalayas_api_key),
        RemoteOKSource(http, settings.remoteok),
    ]
    simplify, covered = settings.simplify, configured_boards(companies)
    sources += [
        SimplifySource(http, board, listing, enabled=simplify.enabled, covered_boards=covered)
        for board, listing in simplify.lists.items()
    ]
    sources.append(HackerNewsSource(http, settings.hn))
    return sources


@dataclass
class Fetched:
    """What one board's fetch returned, before anything is read from it."""

    raws: list[RawJob] = field(default_factory=list)
    error: str | None = None  # see BoardResult
    transient: bool = False  # the error came from a host that looked unwell (SourceError)
    not_run_reason: str | None = None
    incomplete_reason: str | None = None


def fetch_raws(source: JobSource, query: SearchQuery) -> Fetched:
    """The network step: one board's fetch. Never raises: failures go into the result."""
    try:
        return Fetched(raws=source.fetch(query))
    except SourceSkipped as error:
        return Fetched(not_run_reason=str(error))
    except FetchIncomplete as error:
        if source.full_listing:
            # A partial full listing would close every job left out of it, so it's a failure.
            return Fetched(error=f"incomplete fetch: {error.reason}")
        return Fetched(raws=error.raws, incomplete_reason=error.reason)
    except SourceError as error:
        return Fetched(error=str(error), transient=error.transient)
    except Exception as error:  # a bug in one adapter must not stop the others
        log.exception("unexpected error fetching %s", source.label)
        return Fetched(error=f"unexpected {type(error).__name__}: {error}")


def read_board(source: JobSource, fetched: Fetched) -> BoardResult:
    """Read every fetched job's id and normalize it; no filters yet. Pure (no network or
    database), and done once per board however many dashboards then filter it."""
    result = BoardResult(
        label=source.label,
        source=source.name,
        board=source.board,
        full_listing=source.full_listing,
        error=fetched.error,
        not_run_reason=fetched.not_run_reason,
        incomplete_reason=fetched.incomplete_reason,
    )
    if not result.ok:
        return result
    result.fetched = len(fetched.raws)
    for raw in fetched.raws:
        _read_id(source, raw, result)  # first, so a listed-only job still counts as listed
        if raw.listed_only:
            result.listed_only += 1
            continue
        try:
            result.listings.append(source.normalize(raw))
        except Exception as error:  # a malformed job (or adapter bug) skips only this job
            log.warning("skipped a job from %s: %s: %s", source.label, type(error).__name__, error)
            result.skipped += 1
    return result


def filter_board(
    board: BoardResult,
    keywords: list[str],
    search: SearchDefaults,
    now: datetime,
    classify: Classify | None = None,
) -> BoardResult:
    """One dashboard's view of a read board: a copy with `matched` and `rejected` filled in.

    With `classify` and `search.job_types` set, a job whose type the rules couldn't tell and that
    passes every other filter gets its type from `classify` before the job-type filter runs.
    The board's own fields (`seen_ids`, counts) are shared with the original, not copied: treat
    them as read-only.
    """
    listings: list[Listing] = []
    matched: list[Listing] = []
    rejected: Counter[str] = Counter()
    for listing in board.listings:
        reason = reject_reason(listing, keywords, search, now)
        # Only with a job-type preference: otherwise the answer changes no filter and no score
        # check, and each one costs seconds of local model time.
        wanted = classify and search.job_types and listing.employment_type is None
        if wanted and reason in (None, JOB_TYPE_REASON):
            listing = _classified(listing, classify, board.label)
            reason = reject_reason(listing, keywords, search, now)
        listings.append(listing)
        if reason:
            rejected[reason] += 1
        else:
            matched.append(listing)
    return replace(board, listings=listings, matched=matched, rejected=rejected)


def process_board(
    source: JobSource,
    query: SearchQuery,
    search: SearchDefaults,
    now: datetime,
    classify: Classify | None = None,
) -> BoardResult:
    """Fetch, normalize and filter one board. Never raises: failures go into the result."""
    board = read_board(source, fetch_raws(source, query))
    return filter_board(board, query.keywords, search, now, classify)


def _classified(listing: Listing, classify: Classify, label: str) -> Listing:
    try:
        job_type = classify(listing)
    except Exception:  # a bug here must not lose the job; it stays undecided
        log.exception("couldn't classify a job from %s", label)
        return listing
    return listing.model_copy(update={"employment_type": job_type}) if job_type else listing


def _read_id(source: JobSource, raw: RawJob, result: BoardResult) -> None:
    try:
        result.seen_ids.add(source.external_id(raw))
    except Exception:
        result.unknown_ids += 1


def collect(
    sources: list[JobSource],
    query: SearchQuery,
    search: SearchDefaults,
    now: datetime,
    on_result: Callable[[BoardResult], None] | None = None,
) -> IngestReport:
    """Fetch, normalize and filter every source. `on_result` is called after each board, so the
    CLI can show progress."""
    jobs: list[Listing] = []
    results: list[BoardResult] = []
    rejected: Counter[str] = Counter()

    for source in sources:
        if isinstance(source, SearchSource) and source.budget is not None:
            result = BoardResult(
                label=source.label,
                source=source.name,
                board=source.board,
                not_run_reason=DRY_RUN_REASON,
            )
        else:
            result = process_board(source, query, search, now)
        jobs += result.matched
        rejected += result.rejected
        results.append(result)
        if on_result:
            on_result(result)

    # Newest first; jobs without a date sort last.
    jobs.sort(key=lambda job: (job.posted_at is not None, job.posted_at or now), reverse=True)
    return IngestReport(jobs=jobs, results=results, rejected=rejected)

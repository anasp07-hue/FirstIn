"""Fetch jobs from every company board in the config.

    uv run python -m app.ingest --dashboard "<name>"
        Refresh a dashboard: search for its keywords and save the matching jobs (see
        app/ingest/refresh.py). Create dashboards with `python -m app.dashboards create`.

    uv run python -m app.ingest --all
        Refresh every dashboard in one pass: each company board is fetched once for all of them.

    uv run python -m app.ingest --dry-run --keyword "<kw>[, <kw2>]" [--include-similar | --exact]
        Print the jobs that would match, as a table. Nothing is saved.

    uv run python -m app.ingest --merge-duplicates [--dry-run]
        Merge jobs stored twice from different sources (app/ingest/merge.py, ADR 0033).

A job matches if its title contains any keyword (plus, with --include-similar, the terms
grouped with it in keyword groups) and it passes the search defaults in config.yaml.
"""

import argparse
import sys
import time
from datetime import UTC, datetime
from typing import TextIO

from sqlalchemy import Engine
from sqlmodel import Session

from app.config import (
    AppConfig,
    CompanyBoards,
    ConfigError,
    SearchDefaults,
    SourcesConfig,
    load_companies,
    load_config,
    load_keyword_groups,
)
from app.dashboards.keywords import add_similar_flags, parse_keywords
from app.dashboards.service import DashboardError, get_dashboard, list_dashboards
from app.dashboards.similar import SimilarTitleFinder
from app.db import open_database
from app.ingest.board_cache import board_cache
from app.ingest.filters import expand_keywords
from app.ingest.job_type_llm import JobTypeClassifier
from app.ingest.merge import merge_duplicates
from app.ingest.refresh import BoardOutcome, RefreshReport, refresh_dashboards
from app.ingest.run import BoardResult, IngestReport, build_sources, collect
from app.llm import Embedder, LLMProvider, build_provider
from app.llm.calls import DbCallLog
from app.resume.errors import ResumeError
from app.scoring.service import describe_run, load_context, score_all
from app.settings import load_env_settings
from app.sources.base import JobSource, Listing, SearchQuery
from app.sources.http import PoliteHttp, host_intervals, make_client
from app.sources.job_type import JOB_TYPES
from app.sources.keys import SourceKeys

EXIT_OK, EXIT_FAILED = 0, 1

# (header, width) — URL is last and never truncated, so it stays clickable.
COLUMNS = [
    ("POSTED", 10),
    ("SOURCE", 10),
    ("COMPANY", 14),
    ("TITLE", 48),
    ("LOCATION", 28),
    ("TYPE", 10),
]
REMOTE_LABELS = {True: "yes", False: "no", None: "?"}


def _fit(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def _row(job: Listing) -> str:
    cells = [
        job.posted_at.strftime("%Y-%m-%d") if job.posted_at else "-",
        job.source,
        job.company,
        job.title,
        job.location or "-",
        job.employment_type or "full-time?",  # "?" = undecided, assumed full-time
    ]
    fitted = [
        _fit(cell, width).ljust(width) for cell, (_, width) in zip(cells, COLUMNS, strict=True)
    ]
    return "  ".join([*fitted, REMOTE_LABELS[job.remote].ljust(6), job.url])


def print_table(jobs: list[Listing], out: TextIO) -> None:
    header = [name.ljust(width) for name, width in COLUMNS]
    print("  ".join([*header, "REMOTE", "URL"]), file=out)
    for job in jobs:
        print(_row(job), file=out)


def _board_line(result: BoardResult) -> str:
    if result.not_run_reason:
        return f"  {result.label:<24} NOT RUN: {result.not_run_reason}"
    counts = f"fetched {result.fetched:>4}  kept {result.kept:>3}  skipped {result.skipped}"
    if result.listed_only:
        counts += f"  id only {result.listed_only}"
    status = f"  ERROR: {result.error}" if result.error else ""
    return f"  {result.label:<24} {counts}{status}{_incomplete(result)}"


def _incomplete(result: BoardResult) -> str:
    if not result.incomplete_reason:
        return ""
    return (
        f"  (incomplete: {result.incomplete_reason}; the next refresh searches these dates again)"
    )


def _boards_line(ok: int, total: int, not_run: int) -> str:
    line = f"Boards: {ok} ok, {total - ok - not_run} failed"
    return line + (f", {not_run} not run" if not_run else "")


def print_summary(report: IngestReport, out: TextIO) -> None:
    companies = len({job.company for job in report.jobs})
    print(f"\n{len(report.jobs)} matching jobs from {companies} companies.", file=out)
    if report.rejected:
        reasons = ", ".join(f"{reason}: {n}" for reason, n in report.rejected.most_common())
        print(f"Filtered out: {reasons}", file=out)
    print(_boards_line(report.boards_ok, len(report.results), report.boards_not_run), file=out)
    for result in report.results:
        print(_board_line(result), file=out)


def dry_run(
    keywords: list[str],
    companies: CompanyBoards,
    search: SearchDefaults,
    http: PoliteHttp,
    now: datetime,
    out: TextIO = sys.stdout,
    settings: SourcesConfig | None = None,
    keys: SourceKeys | None = None,
) -> int:
    sources = build_sources(companies, http, settings, keys, search.max_age_days)
    if not sources:
        print(
            "No job sources configured; add company boards to data/companies.yaml or "
            "config.yaml, or enable a search API under sources: in config.yaml.",
            file=out,
        )
        return EXIT_FAILED
    print(f"Searching job titles for: {', '.join(keywords)}", file=out)
    print(f"Fetching {len(sources)} boards (about 1 request/second)...", file=out)
    report = collect(
        sources,
        SearchQuery(
            keywords=keywords, exclude_keywords=search.exclude_keywords, job_types=search.job_types
        ),
        search,
        now,
        # Progress on stderr, so the table on stdout stays clean if it's piped to a file.
        on_result=lambda result: print(f"  done {result.label}", file=sys.stderr),
    )
    print(file=out)
    print_table(report.jobs, out)
    print_summary(report, out)
    return EXIT_OK if report.boards_ok else EXIT_FAILED


def _refresh_line(outcome: BoardOutcome) -> str:
    result, counts = outcome.result, outcome.counts
    if result.not_run_reason:
        return f"  {result.label:<24} NOT RUN: {result.not_run_reason}"
    if result.error:
        return f"  {result.label:<24} ERROR: {result.error}"
    line = (
        f"  {result.label:<24} fetched {result.fetched:>4}  matched {result.kept:>3}  "
        f"new {counts.new:>3}  updated {counts.updated:>3}  closed {counts.closed:>3}"
    )
    if result.since:
        line += f"  since {result.since:%Y-%m-%d}"
    if result.calls:
        line += f"  calls {result.calls}"
    if result.cached_at:
        line += f"  cached (fetched {result.cached_at.astimezone():%H:%M})"
    if counts.reopened:
        line += f"  reopened {counts.reopened}"
    if result.skipped:
        line += f"  skipped {result.skipped}"
    if result.listed_only:
        line += f"  id only {result.listed_only}"
    if counts.duplicate_ids:
        line += f"  already stored under another board {counts.duplicate_ids}"
    if counts.close_skipped_reason and result.full_listing:
        line += f"  (not closing: {counts.close_skipped_reason})"
    return line + _incomplete(result)


def print_refresh_summary(report: RefreshReport, out: TextIO) -> None:
    added = sum(board.counts.added for board in report.boards)
    new = sum(board.counts.new for board in report.boards)
    updated = sum(board.counts.updated for board in report.boards)
    closed = sum(board.counts.closed for board in report.boards)
    print(
        f"\n{added} jobs added to the dashboard, {new} new overall, "
        f"{updated} updated, {closed} closed.",
        file=out,
    )
    print(_boards_line(report.boards_ok, len(report.boards), report.boards_not_run), file=out)
    for outcome in report.boards:
        print(_refresh_line(outcome), file=out)


def score_new_jobs(
    engine: Engine, config: AppConfig, embedder: Embedder | None, out: TextIO
) -> None:
    """Score what the refresh stored (FR-9). A missing resume skips scoring; it isn't a failure."""
    try:
        run = score_all(engine, load_context(config, embedder))
    except (ConfigError, ResumeError) as error:
        print(f"\nNot scoring jobs: {error}", file=out)
        return
    print(f"\n{describe_run(run)}", file=out)


def refresh(
    name: str | None,
    engine: Engine,
    sources: list[JobSource],
    groups: list[list[str]],
    search: SearchDefaults,
    out: TextIO = sys.stdout,
    config: AppConfig | None = None,
    llm: LLMProvider | None = None,
    secrets: list[str] | None = None,
) -> int:
    """Refresh the dashboard called `name` (None = every dashboard, in one pass), then score
    the jobs if `config` is given.

    With `llm`, the refresh also asks it for job types the rules can't tell and for similar
    titles, and scoring uses it for the semantic component.
    """
    if not sources:
        print(
            "No job sources configured; add company boards to data/companies.yaml or "
            "config.yaml, or enable a search API under sources: in config.yaml.",
            file=out,
        )
        return EXIT_FAILED
    with Session(engine) as session:
        dashboards = list_dashboards(session) if name is None else [get_dashboard(session, name)]
        names = {dashboard.id: dashboard.name for dashboard in dashboards if dashboard.id}
    if not names:
        print("No dashboards yet; create one with `python -m app.dashboards create`.", file=out)
        return EXIT_FAILED
    classify = JobTypeClassifier(engine, llm) if llm else None
    similar = SimilarTitleFinder(engine, llm) if llm else None
    plural = "" if len(names) == 1 else "s"
    what = f'"{name}"' if name else f"{len(names)} dashboard{plural}"
    print(
        f"Refreshing {what} from {len(sources)} boards (in parallel by host, about 1 request/"
        "second each)...",
        file=out,
    )
    started = time.monotonic()
    # source -> seconds until its last board was saved. Saving waits for the fetch, so this is
    # the host's fetch time unless the main thread fell behind (the LLM deciding job types).
    host_done: dict[str, float] = {}

    def progress(dashboard_id: int, outcome: BoardOutcome) -> None:
        result = outcome.result
        if result.full_listing:
            host_done[result.source] = time.monotonic() - started
        suffix = f"  ({names[dashboard_id]})" if len(names) > 1 else ""
        print(f"  done {result.label}{suffix}", file=sys.stderr)

    reports = refresh_dashboards(
        engine,
        list(names),
        sources,
        groups,
        search,
        on_board=progress,
        classify=classify,
        similar=similar,
        secrets=secrets or [],
        search_overlap_days=config.sources.search_overlap_days if config else 2,
        cache=board_cache(config) if config else None,
    )
    for dashboard_id, report in reports.items():
        if len(names) > 1:
            print(f"\n== {names[dashboard_id]} ==", file=out)
        print(f"Searched job titles for: {', '.join(report.keywords)}", file=out)
        print_refresh_summary(report, out)
    print(f"\n{_timing_line(time.monotonic() - started, host_done, reports)}", file=out)
    if similar and (similar.asked or similar.problem):
        print(similar.describe(), file=out)
    if classify and (classify.asked or classify.cached or classify.deferred or classify.problem):
        print(classify.describe(), file=out)
    if config is not None:
        score_new_jobs(engine, config, llm, out)
    return EXIT_OK if any(report.boards_ok for report in reports.values()) else EXIT_FAILED


def _timing_line(
    total_s: float, host_done: dict[str, float], reports: dict[int, RefreshReport]
) -> str:
    """How long the refresh took, when each host's last board was saved (boards that didn't run
    don't count), and how many boards came from the cache. The host with the most boards sets
    the pace of the company boards (FR-8b), unless saving fell behind."""
    first = next(iter(reports.values()))
    boards: dict[str, int] = {}
    cached = 0
    for outcome in first.boards:
        if outcome.result.full_listing and outcome.result.not_run_reason is None:
            boards[outcome.result.source] = boards.get(outcome.result.source, 0) + 1
            cached += outcome.result.cached_at is not None
    hosts = ", ".join(
        f"{source} {boards[source]} boards by {_duration(host_done[source])}"
        for source in sorted(host_done, key=host_done.__getitem__, reverse=True)
        if source in boards
    )
    line = f"Took {_duration(total_s)}"
    if hosts:
        line += f" (company boards saved per host: {hosts}; {cached} from the cache)"
    return line


def _duration(seconds: float) -> str:
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes}m{rest:02d}s" if minutes else f"{rest}s"


def merge_command(engine: Engine, dry_run: bool, out: TextIO = sys.stdout) -> int:
    with Session(engine) as session:
        merges = merge_duplicates(session, dry_run=dry_run)
        for merge in merges:
            kept, removed = merge.kept, merge.removed
            verb = "would merge" if dry_run else "merged"
            line = (
                f"{verb} #{removed.id} into #{kept.id}: {kept.company} / {kept.title} "
                f"({removed.location or '-'} -> {kept.location or '-'})"
            )
            if merge.skipped_reason:
                line = (
                    f"skipped #{removed.id} and #{kept.id} ({kept.title}): {merge.skipped_reason}"
                )
            print(line, file=out)
    done = sum(1 for merge in merges if merge.skipped_reason is None)
    print(f"{done} duplicate(s) {'found' if dry_run else 'merged'}.", file=out)
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.ingest")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dashboard", metavar="NAME", help="refresh this dashboard and save jobs")
    mode.add_argument(
        "--all", action="store_true", help="refresh every dashboard (each board fetched once)"
    )
    mode.add_argument(
        "--merge-duplicates",
        action="store_true",
        help="merge jobs stored twice from different sources (with --dry-run: only list them)",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="print matching jobs for --keyword without saving"
    )
    parser.add_argument(
        "--keyword",
        action="append",
        help='dry run only; e.g. "data engineer, analytics engineer" (a job matches any)',
    )
    add_similar_flags(parser)
    parser.add_argument(
        "--job-type",
        action="append",
        choices=JOB_TYPES,
        help="keep only this job type (repeatable); overrides search.job_types in config.yaml",
    )
    args = parser.parse_args(argv)
    if args.merge_duplicates:
        if args.keyword or args.job_type or not args.include_similar:
            parser.error("--merge-duplicates takes only --dry-run")
        try:
            config = load_config()
        except ConfigError as error:
            print(error, file=sys.stderr)
            return EXIT_FAILED
        return merge_command(open_database(config.database_path), dry_run=args.dry_run)
    if not (args.dashboard or args.all or args.dry_run):
        parser.error("one of --dashboard, --all, --dry-run or --merge-duplicates is required")
    if args.dry_run and (args.dashboard or args.all):
        parser.error("--dry-run can't be used with --dashboard or --all")
    keywords: list[str] = []
    if args.dry_run:
        try:
            keywords = parse_keywords(",".join(args.keyword or []))
        except ValueError as error:
            parser.error(f"--keyword: {error}")
    elif args.keyword:
        parser.error("--keyword is for --dry-run; a dashboard uses its own keywords")

    try:
        config = load_config()
        companies = load_companies(config)
        groups = load_keyword_groups(config)
    except ConfigError as error:
        print(error, file=sys.stderr)
        return EXIT_FAILED
    search = _search(config, args.job_type)
    try:
        env = load_env_settings()
    except ConfigError as error:
        print(error, file=sys.stderr)
        return EXIT_FAILED
    keys = SourceKeys.from_settings(env)
    with make_client() as client:
        http = PoliteHttp(
            client, secrets=keys.secrets(), host_intervals=host_intervals(bool(keys.muse_api_key))
        )
        sources = build_sources(companies, http, config.sources, keys, search.max_age_days)
        if args.dry_run:
            return dry_run(
                expand_keywords(keywords, groups if args.include_similar else []),
                companies,
                search,
                http,
                datetime.now(UTC),
                settings=config.sources,
                keys=keys,
            )
        try:
            engine = open_database(config.database_path)
            llm = build_provider(env, DbCallLog(engine))
            return refresh(
                None if args.all else args.dashboard,
                engine,
                sources,
                groups,
                search,
                config=config,
                llm=llm,
                secrets=keys.secrets(),
            )
        except (DashboardError, ConfigError) as error:
            print(error, file=sys.stderr)
            return EXIT_FAILED


def _search(config: AppConfig, job_types: list[str] | None) -> SearchDefaults:
    if job_types:
        return config.search.model_copy(update={"job_types": job_types})
    return config.search


if __name__ == "__main__":
    sys.exit(main())

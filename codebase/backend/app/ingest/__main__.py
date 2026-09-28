"""`uv run python -m app.ingest --dry-run --keyword "<kw>" [--keyword ...]`: print matching jobs.

A dry run fetches from every company board in the config, keeps jobs whose title contains any of
the keywords (expanded with keyword groups, unless --no-expand) and that pass the search
defaults, and prints them as a table. Nothing is saved (saving arrives in Stage 3).
"""

import argparse
import sys
from datetime import UTC, datetime
from typing import TextIO

from app.config import (
    CompanyBoards,
    ConfigError,
    SearchDefaults,
    load_companies,
    load_config,
    load_keyword_groups,
)
from app.ingest.filters import expand_keywords
from app.ingest.run import BoardResult, IngestReport, build_sources, collect
from app.sources.base import Job, SearchQuery
from app.sources.http import PoliteHttp, make_client
from app.sources.job_type import JOB_TYPES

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


def _row(job: Job) -> str:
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


def print_table(jobs: list[Job], out: TextIO) -> None:
    header = [name.ljust(width) for name, width in COLUMNS]
    print("  ".join([*header, "REMOTE", "URL"]), file=out)
    for job in jobs:
        print(_row(job), file=out)


def _board_line(result: BoardResult) -> str:
    counts = f"fetched {result.fetched:>4}  kept {result.kept:>3}  skipped {result.skipped}"
    status = f"  ERROR: {result.error}" if result.error else ""
    return f"  {result.label:<24} {counts}{status}"


def print_summary(report: IngestReport, out: TextIO) -> None:
    companies = len({job.company for job in report.jobs})
    print(f"\n{len(report.jobs)} matching jobs from {companies} companies.", file=out)
    if report.rejected:
        reasons = ", ".join(f"{reason}: {n}" for reason, n in report.rejected.most_common())
        print(f"Filtered out: {reasons}", file=out)
    failed = len(report.results) - report.boards_ok
    print(f"Boards: {report.boards_ok} ok, {failed} failed", file=out)
    for result in report.results:
        print(_board_line(result), file=out)


def dry_run(
    keywords: list[str],
    companies: CompanyBoards,
    search: SearchDefaults,
    http: PoliteHttp,
    now: datetime,
    out: TextIO = sys.stdout,
) -> int:
    sources = build_sources(companies, http)
    if not sources:
        print(
            "No company boards configured; add some to data/companies.yaml or config.yaml.",
            file=out,
        )
        return EXIT_FAILED
    print(f"Searching job titles for: {', '.join(keywords)}", file=out)
    print(f"Fetching {len(sources)} boards (about 1 request/second)...", file=out)
    report = collect(
        sources,
        SearchQuery(keywords=keywords),
        search,
        now,
        # Progress on stderr, so the table on stdout stays clean if it's piped to a file.
        on_result=lambda result: print(f"  done {result.label}", file=sys.stderr),
    )
    print(file=out)
    print_table(report.jobs, out)
    print_summary(report, out)
    return EXIT_OK if report.boards_ok else EXIT_FAILED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.ingest")
    parser.add_argument(
        "--keyword",
        action="append",
        required=True,
        help='e.g. "data engineer"; repeat it to search several (a job matches any of them)',
    )
    parser.add_argument(
        "--no-expand",
        action="store_true",
        help="search only the exact keywords given, without their keyword groups",
    )
    parser.add_argument(
        "--job-type",
        action="append",
        choices=JOB_TYPES,
        help="keep only this job type (repeatable); overrides search.job_types in config.yaml",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="print matching jobs without saving them"
    )
    args = parser.parse_args(argv)
    if any(not keyword.strip() for keyword in args.keyword):
        parser.error("--keyword can't be blank")
    if not args.dry_run:
        print("Only --dry-run is supported for now; saving jobs arrives in Stage 3.")
        return EXIT_FAILED
    try:
        config = load_config()
        companies = load_companies(config)
        groups = [] if args.no_expand else load_keyword_groups(config)
    except ConfigError as error:
        print(error, file=sys.stderr)
        return EXIT_FAILED
    search = config.search
    if args.job_type:
        search = search.model_copy(update={"job_types": args.job_type})
    with make_client() as client:
        return dry_run(
            expand_keywords(args.keyword, groups),
            companies,
            search,
            PoliteHttp(client),
            datetime.now(UTC),
        )


if __name__ == "__main__":
    sys.exit(main())

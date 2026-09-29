"""`uv run python -m app.dashboards create|list|delete`: manage dashboards (saved keyword searches).

    create "Data jobs" --keywords "data engineer, analytics engineer" [--include-similar | --exact]
    list
    delete "Data jobs"

Refresh one with `uv run python -m app.ingest --dashboard "Data jobs"`.
"""

import argparse
import sys
from datetime import UTC, datetime
from typing import TextIO

from sqlalchemy import Engine
from sqlmodel import Session

from app.config import ConfigError, load_config
from app.dashboards.keywords import add_similar_flags
from app.dashboards.service import (
    DashboardError,
    create_dashboard,
    delete_dashboard,
    job_counts,
    list_dashboards,
)
from app.db import open_database

EXIT_OK, EXIT_FAILED = 0, 1


def run(args: argparse.Namespace, engine: Engine, now: datetime, out: TextIO) -> int:
    with Session(engine) as session:
        if args.command == "create":
            dashboard = create_dashboard(
                session, args.name, args.keywords, args.include_similar, now
            )
            similar = "including similar listings" if dashboard.include_similar else "exact"
            print(
                f'Created "{dashboard.name}": {", ".join(dashboard.keywords)} ({similar})', file=out
            )
            print(
                f'Fill it with: uv run python -m app.ingest --dashboard "{dashboard.name}"',
                file=out,
            )
        elif args.command == "list":
            dashboards = list_dashboards(session)
            if not dashboards:
                print(
                    'No dashboards yet. Create one with: create "<name>" --keywords "<kw>"',
                    file=out,
                )
            counts = job_counts(session)
            for dashboard in dashboards:
                assert dashboard.id is not None
                open_, total = counts.get(dashboard.id, (0, 0))
                refreshed = (
                    dashboard.last_refreshed_at.strftime("%Y-%m-%d %H:%M UTC")
                    if dashboard.last_refreshed_at
                    else "never"
                )
                similar = "" if dashboard.include_similar else "  [exact]"
                print(f"{dashboard.name}{similar}", file=out)
                print(f"  keywords:  {', '.join(dashboard.keywords)}", file=out)
                print(f"  jobs:      {open_} open, {total - open_} closed", file=out)
                print(f"  refreshed: {refreshed}", file=out)
        elif args.command == "delete":
            delete_dashboard(session, args.name)
            print(f'Deleted "{args.name}" (its jobs are kept).', file=out)
    return EXIT_OK


def main(argv: list[str] | None = None, engine: Engine | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.dashboards")
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser("create", help="create a dashboard")
    create.add_argument("name")
    create.add_argument(
        "--keywords",
        required=True,
        help='comma-separated, e.g. "data engineer, analytics engineer"; a job matches any',
    )
    add_similar_flags(create)

    commands.add_parser("list", help="list dashboards with their job counts")

    delete = commands.add_parser("delete", help="delete a dashboard (its jobs are kept)")
    delete.add_argument("name")

    args = parser.parse_args(argv)
    try:
        engine = engine or open_database(load_config().database_path)
        return run(args, engine, datetime.now(UTC), sys.stdout)
    except (ConfigError, DashboardError) as error:
        print(error, file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())

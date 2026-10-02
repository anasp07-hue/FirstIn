"""`uv run python -m app.scoring rescore [--force]` · `show JOB_ID` · `top [--dashboard NAME]`

rescore  Score jobs that have no score or a stale one (spec FR-12). `--force` recomputes all.
show     Print one job's score, priority and explanation.
top      List the best-scoring jobs, newest first within a score; optionally one dashboard's.
label-sheet  Write ~30 jobs to data/private/labels.yaml for you to rate good / ok / bad (Stage 4c).

Scores are also computed automatically after `python -m app.ingest --dashboard`.
"""

import argparse
import sys
from pathlib import Path
from typing import TextIO

from sqlalchemy import Engine
from sqlmodel import Session, col, select

from app.config import ConfigError, load_config
from app.db import open_database
from app.models import Dashboard, DashboardJob, Job, MatchScore
from app.resume.errors import ResumeError
from app.scoring.explain import format_explanation
from app.scoring.labels import write_sheet
from app.scoring.service import describe_run, load_context, score_all
from app.scoring.types import Explanation, Priority, ScoreResult

EXIT_OK, EXIT_FAILED = 0, 1


def show(engine: Engine, job_id: int, out: TextIO) -> int:
    with Session(engine) as session:
        job, score = (
            session.get(Job, job_id),
            session.exec(select(MatchScore).where(MatchScore.job_id == job_id)).first(),
        )
        if job is None or score is None:
            print(f"No scored job with id {job_id}. Run `python -m app.scoring rescore`.", file=out)
            return EXIT_FAILED
        result = ScoreResult(
            total=score.total,
            priority=Priority(score.priority),
            semantic=score.semantic,
            keyword=score.keyword,
            requirements=score.requirements,
            explanation=Explanation.model_validate(score.explanation_json),
        )
        print(f"{job.title} at {job.company} ({job.location or 'no location'})", file=out)
        print(format_explanation(result), file=out)
    return EXIT_OK


def top(engine: Engine, dashboard: str | None, limit: int, out: TextIO) -> int:
    with Session(engine) as session:
        query = select(Job, MatchScore).join(MatchScore, col(MatchScore.job_id) == col(Job.id))
        if dashboard:
            found = session.exec(select(Dashboard).where(Dashboard.name == dashboard)).first()
            if found is None:
                print(f'No dashboard named "{dashboard}".', file=out)
                return EXIT_FAILED
            query = query.join(DashboardJob, col(DashboardJob.job_id) == col(Job.id)).where(
                DashboardJob.dashboard_id == found.id
            )
        rows = session.exec(
            query.order_by(col(MatchScore.total).desc(), col(Job.posted_at).desc()).limit(limit)
        ).all()
        for job, score in rows:
            print(
                f"{score.total:>3} {score.priority.title():<6} #{job.id:<5} "
                f"{job.company[:18]:<18} {job.title[:50]}",
                file=out,
            )
    return EXIT_OK


def label_sheet(engine: Engine, path: Path, count: int, force: bool, out: TextIO) -> int:
    if path.exists() and not force:
        print(f"{path} already exists; --force would overwrite your labels.", file=out)
        return EXIT_FAILED
    with Session(engine) as session:
        written = write_sheet(session, path, count)
    if written == 0:
        print("No scored open jobs to label. Run `python -m app.scoring rescore` first.", file=out)
        return EXIT_FAILED
    print(f"Wrote {written} jobs to {path}. Set each `label:` to good, ok or bad.", file=out)
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.scoring")
    commands = parser.add_subparsers(dest="command", required=True)
    rescore = commands.add_parser("rescore", help="score new and stale jobs")
    rescore.add_argument("--force", action="store_true", help="recompute every job")
    one = commands.add_parser("show", help="explain one job's score")
    one.add_argument("job_id", type=int)
    best = commands.add_parser("top", help="list the best-scoring jobs")
    best.add_argument("--dashboard", metavar="NAME")
    best.add_argument("--limit", type=int, default=20)
    sheet = commands.add_parser("label-sheet", help="write jobs for you to rate")
    sheet.add_argument("--count", type=int, default=30)
    sheet.add_argument("--force", action="store_true", help="overwrite an existing sheet")
    args = parser.parse_args(argv)

    try:
        config = load_config()
        engine = open_database(config.database_path)
        if args.command == "show":
            return show(engine, args.job_id, sys.stdout)
        if args.command == "label-sheet":
            return label_sheet(engine, config.labels_path, args.count, args.force, sys.stdout)
        if args.command == "top":
            return top(engine, args.dashboard, args.limit, sys.stdout)
        ctx = load_context(config)
    except (ConfigError, ResumeError) as error:
        print(error, file=sys.stderr)
        return EXIT_FAILED
    print(describe_run(score_all(engine, ctx, force=args.force)))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

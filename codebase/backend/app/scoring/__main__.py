"""`uv run python -m app.scoring rescore [--force]` · `show JOB_ID` · `top [--dashboard NAME]`

rescore  Score jobs that have no score or a stale one (spec FR-12). `--force` recomputes all.
show     Print one job's score, priority and explanation.
top      List the best-scoring jobs, newest first within a score; optionally one dashboard's.
evaluate     Compare scores with your labels in data/private/labels.yaml (Stage 4c).
tune         Try other weights against your labels and show which rank best (changes nothing).
label-sheet  Write ~30 jobs to data/private/labels.yaml for you to rate good / ok / bad (Stage 4c).

Scores are also computed automatically after `python -m app.ingest --dashboard`.
"""

import argparse
import sys
from pathlib import Path
from typing import TextIO

from sqlalchemy import Engine
from sqlmodel import Session, col, select

from app.config import AppConfig, ConfigError, load_config
from app.db import open_database
from app.llm import build_provider
from app.llm.calls import DbCallLog
from app.models import Dashboard, DashboardJob, Job, MatchScore
from app.resume.errors import ResumeError
from app.scoring.caps import ceiling
from app.scoring.evaluation import (
    Rated,
    concordance,
    mean_by_label,
    priority_table,
    try_weights,
    weight_grid,
    worst_misses,
)
from app.scoring.explain import format_explanation
from app.scoring.labels import LabelsError, load_labels, write_sheet
from app.scoring.service import describe_run, load_context, score_all
from app.scoring.types import Explanation, Priority, ScoreResult
from app.settings import load_env_settings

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


def _rated(engine: Engine, config: AppConfig) -> list[Rated]:
    labels = load_labels(config.labels_path)
    rated: list[Rated] = []
    with Session(engine) as session:
        for item in labels:
            job = session.get(Job, item.job_id)
            score = session.exec(select(MatchScore).where(MatchScore.job_id == item.job_id)).first()
            if job is None or score is None:
                continue  # deleted or not scored since the sheet was written
            rated.append(
                Rated(
                    item.job_id,
                    item.label,
                    score.total,
                    score.semantic,
                    score.keyword,
                    score.requirements,
                    f"{job.title[:40]} ({job.company})",
                    ceiling(
                        job, Explanation.model_validate(score.explanation_json), config.scoring
                    ),
                )
            )
    return rated


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def evaluate(engine: Engine, config: AppConfig, out: TextIO) -> int:
    rated = _rated(engine, config)
    counts = {label: sum(r.label == label for r in rated) for label in ("good", "ok", "bad")}
    print(
        f"{len(rated)} labelled jobs: "
        f"{counts['good']} good, {counts['ok']} ok, {counts['bad']} bad",
        file=out,
    )
    items = [(r.label, float(r.total)) for r in rated]
    overall, good_bad = concordance(items), concordance(items, only=("good", "bad"))
    print(
        f"Ranking agreement with your labels (50% = coin flip): {_pct(overall)} overall, "
        f"{_pct(good_bad)} good-vs-bad",
        file=out,
    )
    if counts["good"] < 3 or counts["bad"] < 3:
        print("  Too few good or bad labels for this to mean much.", file=out)
    print(
        "Average score by label: "
        + ", ".join(f"{label} {mean:.0f}" for label, mean in mean_by_label(rated).items()),
        file=out,
    )
    print("Priority by label:", file=out)
    for label, row in priority_table(rated, config.scoring.priority_thresholds).items():
        print(
            f"  {label:<5} " + "  ".join(f"{p} {row.get(p, 0)}" for p in ("high", "medium", "low")),
            file=out,
        )
    for high, low in worst_misses(rated):
        print(
            f"  miss: {high.label} {high.title} scored {high.total}, "
            f"below {low.label} {low.title} at {low.total}",
            file=out,
        )
    return EXIT_OK


def tune(engine: Engine, config: AppConfig, out: TextIO) -> int:
    rated = _rated(engine, config)
    trials = try_weights(rated, weight_grid(), config.scoring.weights)
    if not trials:
        print("Need labels with at least two different ratings to compare weights.", file=out)
        return EXIT_FAILED
    current = config.scoring.weights
    print("semantic keyword requirements  agreement", file=out)
    for trial in trials[:8]:
        w = trial.weights
        print(
            f"   {w.semantic:.1f}     {w.keyword:.1f}      {w.requirements:.1f}"
            f"         {trial.concordance:.0%}",
            file=out,
        )
    here = next((t for t in trials if t.weights == current), None)
    print(
        f"Current ({current.semantic}/{current.keyword}/{current.requirements}): "
        f"{_pct(here.concordance) if here else 'not on the 0.1 grid'}",
        file=out,
    )
    print(
        f"With {len(rated)} labels, differences of a few points are noise; keep the current "
        "weights unless one is clearly better.",
        file=out,
    )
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
    commands.add_parser("evaluate", help="compare scores with your labels")
    commands.add_parser("tune", help="try other weights against your labels")
    sheet = commands.add_parser("label-sheet", help="write jobs for you to rate")
    sheet.add_argument("--count", type=int, default=30)
    sheet.add_argument("--force", action="store_true", help="overwrite an existing sheet")
    args = parser.parse_args(argv)

    try:
        config = load_config()
        engine = open_database(config.database_path)
        if args.command == "show":
            return show(engine, args.job_id, sys.stdout)
        if args.command == "evaluate":
            return evaluate(engine, config, sys.stdout)
        if args.command == "tune":
            return tune(engine, config, sys.stdout)
        if args.command == "label-sheet":
            return label_sheet(engine, config.labels_path, args.count, args.force, sys.stdout)
        if args.command == "top":
            return top(engine, args.dashboard, args.limit, sys.stdout)
        llm = build_provider(load_env_settings(), DbCallLog(engine))
        ctx = load_context(config, llm)
    except (ConfigError, ResumeError, LabelsError) as error:
        print(error, file=sys.stderr)
        return EXIT_FAILED
    print(describe_run(score_all(engine, ctx, force=args.force)))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

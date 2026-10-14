"""`uv run python -m app.tailoring tailor JOB_ID` · `eval [--resume PATH] [--only NAME ...]`
· `corpus`

tailor  Tailor your resume for one saved job and save it as a new version, like the dashboard's
        "Tailor resume" button: the PDF and DOCX go to generated/job-<id>/v<N>.*, and the ATS check
        (what a parser reads back from them) is printed.
eval    Tailor for each fixture listing in tests/tailoring/fixtures/eval/ and report validity,
        problems, coverage and latency. Results go to data/private/tailoring_eval/ because they
        contain your resume. Run it before and after every prompt or model change.
corpus  Run the fabrication check on the hand-labelled rewrites in
        tests/tailoring/fixtures/rewrites.yaml and print its precision and recall. No model.
        Run it after every change to the checker (ADR 0024).
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import TextIO

from app.config import REPO_ROOT, AppConfig, ConfigError, load_config
from app.db import open_database
from app.llm import LLMError, build_provider
from app.llm.calls import DbCallLog
from app.resume.errors import ResumeError
from app.scoring.service import load_context
from app.scoring.skills import load_matcher
from app.settings import load_env_settings
from app.tailoring.ats_check import AtsReport, RenderedResume
from app.tailoring.corpus import report as corpus_report
from app.tailoring.corpus import run_corpus
from app.tailoring.evaluate import (
    RecordingLog,
    ats_lines,
    comparison,
    evaluate_one,
    load_listings,
    piece_report,
    rewording,
    summarize,
)
from app.tailoring.service import JobNotFound, tailor_job, write_private

EXIT_OK, EXIT_FAILED = 0, 1
EVAL_OUT = REPO_ROOT / "data" / "private" / "tailoring_eval"


def _stamp() -> str:
    """A file-name time stamp, to the microsecond: two runs never share one."""
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def run_tailor(config: AppConfig, job_id: int, out: TextIO) -> int:
    engine = open_database(config.database_path)
    llm = build_provider(load_env_settings(), DbCallLog(engine))
    ctx = load_context(config, None)
    print(f"Tailoring job {job_id} with {llm.model} (30-90 s)...", file=out)
    try:
        outcome = tailor_job(engine, llm, ctx, config, job_id)
    except JobNotFound:
        print(f"No job with id {job_id}.", file=out)
        return EXIT_FAILED
    print(f"Tailored by {outcome.result.model}\n", file=out)
    print("\n".join(piece_report(outcome.result, ctx.resume)), file=out)
    saved = outcome.saved
    if saved is None:
        return EXIT_FAILED
    print(f"\nSaved as version {saved.version}:", file=out)
    for relative in (saved.pdf_path, saved.docx_path):
        if relative:
            print(f"  {config.generated_path / relative}", file=out)
    report = AtsReport.model_validate(saved.ats_json)
    print("\nATS check (text read back from each file):", file=out)
    print("\n".join(ats_lines(report)), file=out)
    return EXIT_OK if report.passed else EXIT_FAILED


def run_eval(config: AppConfig, resume: Path | None, only: list[str] | None, out: TextIO) -> int:
    if resume is not None:
        config = config.model_copy(update={"resume_path": resume.resolve()})
    listings = load_listings(only=only)
    if not listings:
        print("No fixture listings matched.", file=out)
        return EXIT_FAILED
    engine = open_database(config.database_path)
    log = RecordingLog(DbCallLog(engine))
    llm = build_provider(load_env_settings(), log)
    ctx = load_context(config, None)
    print(f"Tailoring {len(listings)} listings with {llm.model}...", file=out)
    rows = []
    files: dict[str, RenderedResume] = {}
    stopped = None
    for listing in listings:
        try:
            row, rendered = evaluate_one(llm, log, ctx, listing, config.tailoring, engine)
        except LLMError as error:  # the model went away: keep what's done
            stopped = f"Stopped at {listing.name}: {error}"
            break
        rows.append(row)
        if rendered:
            files[listing.name] = rendered
        print(f"  {listing.name}: {'ok' if row.valid else 'failed'}", file=out, flush=True)
    if not rows:
        print(stopped, file=out)
        return EXIT_FAILED
    EVAL_OUT.mkdir(mode=0o700, parents=True, exist_ok=True)  # results hold your resume
    path = EVAL_OUT / f"{_stamp()}-{llm.model.replace(':', '_').replace('/', '_')}.json"
    results = {
        "model": llm.model,
        "resume": str(config.resume_path),
        "rows": [row.model_dump(mode="json") for row in rows],
    }
    write_private(path, json.dumps(results, indent=2).encode())
    folder = path.with_suffix("")  # the rendered files, to open and copy text from by hand
    if files:
        folder.mkdir(mode=0o700)
    for name, rendered in files.items():
        for extension, data in (("pdf", rendered.pdf), ("docx", rendered.docx)):
            if data is not None:
                write_private(folder / f"{name}.{extension}", data)
    report = path.with_suffix(".md")
    write_private(report, comparison(rows, ctx.resume).encode())
    print(summarize(rows), file=out)
    print(rewording(rows, ctx.resume), file=out)
    print(f"Full results: {path}", file=out)
    print(f"Before and after, piece by piece: {report}", file=out)
    if files:
        print(f"Rendered files: {folder}", file=out)
    if stopped:
        print(stopped, file=out)
        return EXIT_FAILED
    return EXIT_OK


def run_corpus_check(config: AppConfig, out: TextIO) -> int:
    """Your skills dictionary (with `scoring.extra_skills`), as tailoring uses it."""
    matcher = load_matcher(config.scoring.skills_file, config.scoring.extra_skills)
    results = run_corpus(matcher)
    print(corpus_report(results), file=out)
    unexpected = [r for r in results if r.correct == bool(r.case.known)]
    for row in unexpected:
        state = "now right" if row.correct else "now wrong"
        print(f"Changed from the labels: {row.case.id} is {state}; update its `known`.", file=out)
    return EXIT_FAILED if unexpected else EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tailoring")
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("tailor", help="tailor your resume for one saved job")
    one.add_argument("job_id", type=int)
    run = commands.add_parser("eval", help="measure auto-tailor on the fixture listings")
    run.add_argument("--resume", type=Path, help="resume YAML (default: resume_path in config)")
    run.add_argument("--only", nargs="+", metavar="NAME", help="fixture names, without .yaml")
    commands.add_parser("corpus", help="measure the fabrication check on labelled rewrites")
    args = parser.parse_args(argv)

    try:
        config = load_config()
        if args.command == "tailor":
            return run_tailor(config, args.job_id, sys.stdout)
        if args.command == "corpus":
            return run_corpus_check(config, sys.stdout)
        return run_eval(config, args.resume, args.only, sys.stdout)
    except (ConfigError, ResumeError, LLMError) as error:
        print(error, file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())

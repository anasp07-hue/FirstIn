"""`uv run python -m app.resume check [path]`: validate a master resume and summarize it."""

import argparse
import sys
from pathlib import Path

from app.config import REPO_ROOT, ConfigError, load_config
from app.resume.errors import ResumeNotFoundError, ResumeParseError, ResumeValidationError
from app.resume.loader import load_resume
from app.resume.schema import MasterResume

EXIT_OK, EXIT_INVALID, EXIT_NOT_FOUND = 0, 1, 2


def _summary(resume: MasterResume) -> str:
    bullets = sum(len(job.bullets) for job in resume.experience)
    skills = sum(len(items) for items in resume.skills.values())
    return "\n".join(
        [
            f"  name:           {resume.contact.name}",
            f"  experience:     {len(resume.experience)} roles, {bullets} bullets",
            f"  education:      {len(resume.education)}",
            f"  projects:       {len(resume.projects)}",
            f"  skills:         {skills} in {len(resume.skills)} categories",
            f"  certifications: {len(resume.certifications)}",
        ]
    )


def check(path: Path) -> int:
    try:
        resume = load_resume(path)
    except ResumeNotFoundError:
        example = REPO_ROOT / "data" / "master_resume.example.yaml"
        print(f"No resume found at {path}", file=sys.stderr)
        print(f"Copy the example and fill it in:\n  cp {example} {path}", file=sys.stderr)
        return EXIT_NOT_FOUND
    except ResumeParseError as error:
        print(f"{path} can't be read: {error.reason}", file=sys.stderr)
        return EXIT_INVALID
    except ResumeValidationError as error:
        print(f"{path} has {len(error.errors)} problem(s):", file=sys.stderr)
        for field_error in error.errors:
            print(f"  {field_error}", file=sys.stderr)
        return EXIT_INVALID

    print(f"OK: {path} is a valid master resume")
    print(_summary(resume))
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.resume")
    commands = parser.add_subparsers(dest="command", required=True)
    check_parser = commands.add_parser("check", help="validate a master resume YAML file")
    check_parser.add_argument(
        "path", nargs="?", type=Path, help="resume file (default: resume_path from config.yaml)"
    )
    args = parser.parse_args(argv)
    if args.path:
        return check(args.path)
    try:
        return check(load_config().resume_path)
    except ConfigError as error:
        print(error, file=sys.stderr)
        return EXIT_INVALID


if __name__ == "__main__":
    sys.exit(main())

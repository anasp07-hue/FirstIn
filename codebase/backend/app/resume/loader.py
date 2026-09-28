"""Load the master resume from YAML and validate it. The only part of app.resume that does I/O."""

from pathlib import Path

import yaml
from pydantic import ValidationError

from app.resume.errors import (
    ResumeNotFoundError,
    ResumeParseError,
    ResumeValidationError,
    to_field_error,
)
from app.resume.schema import MasterResume


def load_resume(path: Path | str) -> MasterResume:
    """Read and validate a master resume.

    Raises ResumeNotFoundError, ResumeParseError (not YAML / not a mapping), or
    ResumeValidationError (lists every bad field with a fix).
    """
    path = Path(path)
    if not path.is_file():
        raise ResumeNotFoundError(path)

    try:
        text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(text)
    except yaml.MarkedYAMLError as error:
        mark = error.problem_mark
        if mark is None:
            raise ResumeParseError(path, f"invalid YAML: {error.problem}") from None
        line_number = mark.line + 1
        line = text.splitlines()[mark.line] if mark.line < len(text.splitlines()) else ""
        indent = line[: len(line) - len(line.lstrip())]
        if "\t" in indent:
            # The most common YAML mistake; PyYAML's own message doesn't say what to do.
            raise ResumeParseError(
                path,
                f"line {line_number} is indented with a tab.\n"
                "    fix: YAML needs spaces, so replace the tab with spaces "
                "(2 per level, like the example).",
            ) from None
        where = f"line {line_number}, column {mark.column + 1}"
        raise ResumeParseError(path, f"invalid YAML at {where}: {error.problem}") from None
    except (yaml.YAMLError, UnicodeDecodeError) as error:
        raise ResumeParseError(path, f"can't read the file: {error}") from None

    if data is None:
        raise ResumeParseError(
            path, "the file is empty; start from data/master_resume.example.yaml"
        )
    if not isinstance(data, dict):
        raise ResumeParseError(
            path, "the top level must be sections like `contact:` and `experience:`"
        )

    try:
        return MasterResume.model_validate(data)
    except ValidationError as error:
        raise ResumeValidationError(path, [to_field_error(e) for e in error.errors()]) from None

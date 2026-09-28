"""Turn loader failures into messages that name the exact field and say how to fix it."""

import difflib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, get_args

from pydantic import BaseModel
from pydantic_core import ErrorDetails

from app.resume.dates import EXAMPLES
from app.resume.schema import MasterResume


@dataclass(frozen=True)
class FieldError:
    loc: str  # e.g. "experience[1].dates"
    message: str
    hint: str | None = None

    def __str__(self) -> str:
        return f"{self.loc}: {self.message}" + (f"\n    fix: {self.hint}" if self.hint else "")


class ResumeError(Exception):
    """Base class: the resume couldn't be loaded."""


class ResumeNotFoundError(ResumeError):
    def __init__(self, path: Path) -> None:
        self.path = path
        super().__init__(f"No resume found at {path}")


class ResumeParseError(ResumeError):
    """The file isn't valid YAML, or isn't shaped like a resume at all."""

    def __init__(self, path: Path, reason: str) -> None:
        self.path = path
        self.reason = reason
        super().__init__(f"{path}: {reason}")


class ResumeValidationError(ResumeError):
    """The YAML parsed, but one or more fields are wrong. Holds every error, not just the first."""

    def __init__(self, path: Path, errors: list[FieldError]) -> None:
        self.path = path
        self.errors = errors
        super().__init__(f"{path}: {len(errors)} problem(s)\n" + "\n".join(map(str, errors)))


def format_loc(loc: tuple[int | str, ...]) -> str:
    """("experience", 1, "dates") -> "experience[1].dates"."""
    out = ""
    for part in loc:
        if isinstance(part, int):
            out += f"[{part}]"
        elif part == "[key]":
            out += " (the key)"
        else:
            out += f".{part}" if out else part
    return out or "(top level)"


def _model_in(annotation: Any) -> type[BaseModel] | None:
    """Find the model inside an annotation like `list[Experience]` or `Contact | None`."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    for arg in get_args(annotation):
        found = _model_in(arg)
        if found:
            return found
    return None


def _model_at(loc: tuple[int | str, ...]) -> type[BaseModel] | None:
    """The model that owns the last part of `loc`, e.g. Experience for experience[0].compnay."""
    model: type[BaseModel] | None = MasterResume
    for part in loc[:-1]:
        if isinstance(part, int):
            continue
        if model is None or part not in model.model_fields:
            return None
        model = _model_in(model.model_fields[part].annotation)
    return model


def _unknown_key_hint(loc: tuple[int | str, ...]) -> str | None:
    model = _model_at(loc)
    if model is None:
        return None
    allowed = list(model.model_fields)
    close = difflib.get_close_matches(str(loc[-1]), allowed, n=1)
    guess = f"did you mean `{close[0]}`? " if close else ""
    return f"{guess}Allowed keys here: {', '.join(allowed)}."


def to_field_error(error: ErrorDetails) -> FieldError:
    loc = tuple(error["loc"])
    kind = error["type"]
    given = error.get("input")

    if kind == "missing":
        return FieldError(
            format_loc(loc), "required but missing", f"add a `{loc[-1]}:` line to this entry."
        )
    if kind == "extra_forbidden":
        return FieldError(format_loc(loc), "unknown key", _unknown_key_hint(loc))
    if kind == "string_type" and given is None:
        # `email:` with nothing after it: YAML reads that as null.
        return FieldError(format_loc(loc), "is empty", "fill it in or remove the line.")
    if kind == "string_type":
        return FieldError(
            format_loc(loc),
            f"expected text, got {given!r}",
            'wrap the value in quotes, e.g. phone: "+1 555 010 0000".',
        )
    if kind == "string_too_short":
        return FieldError(format_loc(loc), "is empty", "fill it in or remove the line.")
    if kind == "list_type":
        return FieldError(
            format_loc(loc),
            f"expected a list, got {given!r}",
            "put each item on its own line starting with `- `.",
        )
    if kind in ("dict_type", "model_type"):
        return FieldError(
            format_loc(loc),
            f"expected a section of `key: value` lines, got {given!r}",
            "indent the keys under this heading; compare with data/master_resume.example.yaml.",
        )
    if kind == "date_format":
        return FieldError(format_loc(loc), error["msg"], f"use a format like {EXAMPLES}.")
    return FieldError(format_loc(loc), error["msg"])

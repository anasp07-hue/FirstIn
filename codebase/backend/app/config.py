"""App settings from `config.yaml` at the repo root.

Config says *how the app runs* (where files live, which companies to watch, search defaults).
Data (the resume, jobs) is what the app works on. Keeping them apart means anyone can point the
app at their own files without touching code.
"""

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

# app/config.py -> app -> backend -> codebase -> repo root
REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_FILE = "config.yaml"
BOARD_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class SearchDefaults(BaseModel):
    """Filters applied to every search (FR-5). Dashboards will be able to override them later."""

    model_config = ConfigDict(extra="forbid")

    # A job passes if any of these appears in its location as whole words (case-insensitive),
    # so "US" matches "Seattle, WA, US" but not "Austin". Empty = anywhere.
    locations: list[str] = []
    # include: location match OR remote · only: remote jobs only · exclude: no remote jobs
    remote: Literal["include", "only", "exclude"] = "include"
    # Drop jobs posted longer ago than this. Jobs with no known date are kept. null = no limit.
    max_age_days: int | None = Field(default=30, ge=1)
    # Drop jobs whose title contains any of these words.
    exclude_keywords: list[str] = []


class CompanyBoards(BaseModel):
    """Company job boards per ATS, as `board token: display name`.

    The token is the company's id in the board URL (e.g. `stripe` in
    boards.greenhouse.io/stripe). The display name is how it's shown ("OpenAI", not "Openai").
    """

    model_config = ConfigDict(extra="forbid")

    greenhouse: dict[str, str] = {}
    lever: dict[str, str] = {}
    ashby: dict[str, str] = {}

    @field_validator("greenhouse", "lever", "ashby")
    @classmethod
    def _tokens_are_plain_names(cls, boards: dict[str, str]) -> dict[str, str]:
        # Tokens go into the API URL path, so "../x" or "a?b" would quietly hit the wrong page.
        for token in boards:
            if not BOARD_TOKEN.fullmatch(token):
                raise ValueError(
                    f'board token "{token}" should be the plain name from the careers URL '
                    f"(letters, digits, '.', '_', '-'), e.g. stripe"
                )
        return boards

    def merged_with(self, other: "CompanyBoards") -> "CompanyBoards":
        """Both lists combined; `other` wins when the same token is in both."""
        return CompanyBoards(
            greenhouse=self.greenhouse | other.greenhouse,
            lever=self.lever | other.lever,
            ashby=self.ashby | other.ashby,
        )

    def count(self) -> int:
        return len(self.greenhouse) + len(self.lever) + len(self.ashby)


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resume_path: Path = Path("data/private/master_resume.yaml")
    # Shared starter list of company boards, committed to the repo. null = don't use it.
    companies_file: Path | None = Path("data/companies.yaml")
    # Your own extra companies, added on top of companies_file.
    companies: CompanyBoards = CompanyBoards()
    search: SearchDefaults = SearchDefaults()


class ConfigError(Exception):
    """config.yaml (or a file it points to) is invalid; the message says which setting and why."""


def _read_yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise ConfigError(f"{path} isn't valid YAML: {error}") from None


def _validation_message(path: Path, error: ValidationError, model: type[BaseModel]) -> str:
    problems = "\n".join(
        f"  {'.'.join(map(str, e['loc'])) or '(top level)'}: {e['msg']}" for e in error.errors()
    )
    allowed = ", ".join(model.model_fields)
    return (
        f"{path} has invalid settings:\n{problems}\n"
        f"  fix: allowed settings are {allowed}; see config.example.yaml."
    )


def _resolve(path: Path, root: Path) -> Path:
    path = path.expanduser()  # allow "~/resume.yaml"
    return path if path.is_absolute() else root / path


def load_config(root: Path = REPO_ROOT) -> AppConfig:
    """Read `<root>/config.yaml`, or use defaults if it doesn't exist.

    Relative paths are resolved against `root`, not the current directory, so commands work
    no matter where they're run from.
    """
    path = root / CONFIG_FILE
    raw = _read_yaml(path) if path.exists() else None
    try:
        config = AppConfig.model_validate(raw or {})
    except ValidationError as error:
        raise ConfigError(_validation_message(path, error, AppConfig)) from None
    config.resume_path = _resolve(config.resume_path, root)
    if config.companies_file is not None:
        config.companies_file = _resolve(config.companies_file, root)
    return config


def load_companies(config: AppConfig) -> CompanyBoards:
    """All company boards to fetch: the shared companies_file plus config.yaml's own `companies`."""
    if config.companies_file is None:
        return config.companies
    path = config.companies_file
    if not path.exists():
        raise ConfigError(
            f"companies_file {path} doesn't exist.\n"
            f"  fix: restore it from git, point companies_file at another file, or set it to null."
        )
    try:
        shared = CompanyBoards.model_validate(_read_yaml(path) or {})
    except ValidationError as error:
        raise ConfigError(_validation_message(path, error, CompanyBoards)) from None
    return shared.merged_with(config.companies)

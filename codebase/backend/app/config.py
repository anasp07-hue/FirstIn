"""App settings from `config.yaml` at the repo root.

Config says *how the app runs* (where files live, later score weights and company lists).
Data (the resume, jobs) is what the app works on. Keeping them apart means anyone can point the
app at their own files without touching code.
"""

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

# app/config.py -> app -> backend -> codebase -> repo root
REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_FILE = "config.yaml"


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resume_path: Path = Path("data/private/master_resume.yaml")


class ConfigError(Exception):
    """config.yaml exists but is invalid; the message says which setting and why."""


def load_config(root: Path = REPO_ROOT) -> AppConfig:
    """Read `<root>/config.yaml`, or use defaults if it doesn't exist.

    Relative paths are resolved against `root`, not the current directory, so commands work
    no matter where they're run from.
    """
    path = root / CONFIG_FILE
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else None
        config = AppConfig.model_validate(raw or {})
    except yaml.YAMLError as error:
        raise ConfigError(f"{path} isn't valid YAML: {error}") from None
    except ValidationError as error:
        problems = "\n".join(
            f"  {'.'.join(map(str, e['loc'])) or '(top level)'}: {e['msg']}" for e in error.errors()
        )
        allowed = ", ".join(AppConfig.model_fields)
        raise ConfigError(
            f"{path} has invalid settings:\n{problems}\n"
            f"  fix: allowed settings are {allowed}; see config.example.yaml."
        ) from None
    config.resume_path = config.resume_path.expanduser()  # allow "~/resume.yaml"
    if not config.resume_path.is_absolute():
        config.resume_path = root / config.resume_path
    return config

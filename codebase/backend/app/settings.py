"""Settings from `.env` at the repo root (spec §8).

`.env` holds what differs per machine and must stay out of git: which LLM provider to use, model
names, and (from later stages) API keys. `config.yaml` holds everything else. A variable set in
the shell wins over `.env`, which wins over the defaults below. Settings are read once when a
command or the API starts, so restart the API after editing `.env`.
"""

from pathlib import Path
from typing import Literal

from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.config import REPO_ROOT, ConfigError

# Absolute, because the commands run from codebase/backend and a relative path would miss it.
ENV_FILE = REPO_ROOT / ".env"


class EnvSettings(BaseSettings):
    # extra="ignore": .env also holds keys for later stages that this class doesn't read.
    # env_ignore_empty: a blank `OLLAMA_MODEL=` means "use the default", not "no model".
    model_config = SettingsConfigDict(extra="ignore", env_ignore_empty=True)

    # Which model writes text: "ollama" (local, free) or "claude" (paid, Stage 11).
    llm_provider: Literal["ollama", "claude"] = "ollama"
    # Local generation model. qwen3:14b needs ~16 GB+ RAM; qwen3:8b or qwen3:4b on smaller Macs.
    ollama_model: str = "qwen3:14b"
    # Local embedding model for match scoring. Embeddings always stay local (ADR 0003).
    embed_model: str = "nomic-embed-text"

    # Search-API keys (Stage 9b). Blank or missing = that source is skipped, not failed.
    # SecretStr hides the value in reprs and errors; read it with get_secret_value().
    adzuna_app_id: SecretStr | None = None
    adzuna_app_key: SecretStr | None = None
    jooble_api_key: SecretStr | None = None
    muse_api_key: SecretStr | None = None  # optional: The Muse works without one, more slowly
    # optional: without one, Himalayas shares a public allowance with every keyless caller
    himalayas_api_key: SecretStr | None = None


def load_env_settings(env_file: Path | None = None) -> EnvSettings:
    """Read the shell environment and `env_file` (default: the repo's `.env`, if it exists)."""
    path = env_file or ENV_FILE
    try:
        return EnvSettings(_env_file=path)  # type: ignore[call-arg]
    except ValidationError as error:
        problems = "\n".join(
            f"  {'.'.join(map(str, e['loc'])).upper()}: {e['msg']}"
            for e in error.errors(include_input=False)
        )
        raise ConfigError(
            f"{path} (or the shell environment) has invalid settings:\n{problems}\n"
            "  fix: see .env.example for the allowed values."
        ) from None

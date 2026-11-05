"""Settings from .env: defaults, the file, the shell overriding the file, and clear errors."""

from pathlib import Path

import httpx
import pytest

from app.config import ConfigError, ScoringConfig
from app.settings import load_env_settings


def test_defaults_without_an_env_file() -> None:
    settings = load_env_settings()
    assert (settings.llm_provider, settings.ollama_model, settings.embed_model) == (
        "ollama",
        "qwen3:14b",
        "nomic-embed-text",
    )


def test_the_env_file_is_read_and_blank_values_mean_default(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("LLM_PROVIDER=claude\nOLLAMA_MODEL=\nEMBED_MODEL=other\nADZUNA_APP_ID=\n")
    settings = load_env_settings(env)
    assert (settings.llm_provider, settings.ollama_model, settings.embed_model) == (
        "claude",
        "qwen3:14b",
        "other",
    )


def test_the_shell_wins_over_the_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = tmp_path / ".env"
    env.write_text("LLM_PROVIDER=claude\n")
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    assert load_env_settings(env).llm_provider == "ollama"


def test_an_unknown_provider_is_a_clear_error(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("LLM_PROVIDER=olama\n")
    with pytest.raises(ConfigError, match="LLM_PROVIDER") as raised:
        load_env_settings(env)
    assert ".env.example" in str(raised.value)


def test_embed_model_in_config_yaml_says_where_it_moved() -> None:
    with pytest.raises(ValueError, match="EMBED_MODEL in .env"):
        ScoringConfig.model_validate({"embed_model": "nomic-embed-text"})


def test_tests_cannot_make_live_http_requests() -> None:
    with pytest.raises(RuntimeError, match="must not make live HTTP"), httpx.Client() as client:
        client.get("http://127.0.0.1:11434/api/tags")


def test_search_api_keys_are_read_and_hidden(tmp_path: Path) -> None:
    from app.sources.keys import SourceKeys

    env = tmp_path / ".env"
    env.write_text("ADZUNA_APP_ID=abc123\nADZUNA_APP_KEY=k3y\nJOOBLE_API_KEY=\nMUSE_API_KEY=  \n")
    settings = load_env_settings(env)
    keys = SourceKeys.from_settings(settings)
    assert (keys.adzuna_app_id, keys.adzuna_app_key) == ("abc123", "k3y")
    assert keys.jooble_api_key is None and keys.muse_api_key is None  # blank = no key
    assert keys.secrets() == ["abc123", "k3y"]
    assert "abc123" not in repr(keys) and "k3y" not in repr(settings)

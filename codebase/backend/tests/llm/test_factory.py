"""The provider is local Ollama, with model names from the environment."""

import pytest

from app.llm import build_provider
from app.llm.ollama import OllamaProvider
from app.settings import load_env_settings
from tests.fakes import ListCallLog


def test_the_default_is_local_ollama() -> None:
    llm = build_provider(load_env_settings(), ListCallLog())
    assert isinstance(llm, OllamaProvider)
    assert (llm.name, llm.model, llm.embed_model) == ("ollama", "qwen3:14b", "nomic-embed-text")


def test_model_names_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3:4b")
    monkeypatch.setenv("EMBED_MODEL", "mxbai-embed-large")
    llm = build_provider(load_env_settings(), ListCallLog())
    assert (llm.model, llm.embed_model) == ("qwen3:4b", "mxbai-embed-large")

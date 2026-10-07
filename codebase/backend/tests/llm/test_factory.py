"""Choosing a provider is an env change and nothing else (Stage 7 "done when")."""

import pytest
from pydantic import BaseModel

from app.llm import LLMError, build_provider
from app.llm.claude import ClaudeProvider
from app.llm.ollama import OllamaProvider
from app.settings import load_env_settings
from tests.fakes import FakeProvider, ListCallLog


class Answer(BaseModel):
    text: str


def test_the_default_is_local_ollama() -> None:
    llm = build_provider(load_env_settings(), ListCallLog())
    assert isinstance(llm, OllamaProvider)
    assert (llm.name, llm.model, llm.embed_model) == ("ollama", "qwen3:14b", "nomic-embed-text")


def test_model_names_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3:4b")
    monkeypatch.setenv("EMBED_MODEL", "mxbai-embed-large")
    llm = build_provider(load_env_settings(), ListCallLog())
    assert (llm.model, llm.embed_model) == ("qwen3:4b", "mxbai-embed-large")


def test_switching_to_claude_is_only_an_env_change(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "claude")
    llm = build_provider(load_env_settings(), ListCallLog())
    assert isinstance(llm, ClaudeProvider)
    assert llm.name == "claude"
    assert llm.embed_model == "nomic-embed-text"  # embeddings stay local


def test_the_claude_stub_embeds_locally_and_points_to_stage_11() -> None:
    local = FakeProvider()
    claude = ClaudeProvider(embedder=local)
    assert claude.embed(["python"]) == local.embed(["python"])
    assert len(local.calls) == 2
    with pytest.raises(LLMError, match="Stage 11"):
        claude.generate_json("s", "u", Answer, purpose="check")

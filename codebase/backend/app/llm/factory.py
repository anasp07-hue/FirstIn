"""The one place that picks concrete provider classes (the *composition root*).

Everything else receives an `LLMProvider` or `Embedder` and never names a class, so switching
provider is a change to LLM_PROVIDER in .env and nothing else.
"""

from typing import assert_never

from app.llm.base import CallLog, LLMProvider
from app.llm.claude import ClaudeProvider
from app.llm.ollama import OllamaProvider
from app.settings import EnvSettings


def build_provider(settings: EnvSettings, log: CallLog) -> LLMProvider:
    """The provider LLM_PROVIDER names. Makes no network call; Ollama is first contacted on use."""
    # Built whichever provider is chosen: embeddings always stay local (ADR 0003).
    ollama = OllamaProvider(settings.ollama_model, settings.embed_model, log=log)
    match settings.llm_provider:
        case "ollama":
            return ollama
        case "claude":
            return ClaudeProvider(embedder=ollama)
        case _:
            assert_never(settings.llm_provider)

"""The one place that picks a concrete provider class (the *composition root*).

Everything else receives an `LLMProvider` or `Embedder` and never names a class, so tests hand in
a fake and the rest of the app doesn't change. Ollama is the only real provider (ADR 0032).
"""

from app.llm.base import CallLog, LLMProvider
from app.llm.ollama import OllamaProvider
from app.settings import EnvSettings


def build_provider(settings: EnvSettings, log: CallLog) -> LLMProvider:
    """The local Ollama provider. Makes no network call; Ollama is first contacted on use."""
    return OllamaProvider(settings.ollama_model, settings.embed_model, log=log)

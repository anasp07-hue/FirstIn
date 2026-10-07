"""Language models behind one interface (spec §4.6, ADR 0015).

uv run python -m app.llm check
    Send one small JSON request and one embedding to the configured models and print how
    long each took and how many tokens it used.
"""

from app.llm.base import (
    CallLog,
    CallRecord,
    Embedder,
    EmbeddingError,
    LLMError,
    LLMOutputError,
    LLMProvider,
)
from app.llm.factory import build_provider

__all__ = [
    "CallLog",
    "CallRecord",
    "Embedder",
    "EmbeddingError",
    "LLMError",
    "LLMOutputError",
    "LLMProvider",
    "build_provider",
]

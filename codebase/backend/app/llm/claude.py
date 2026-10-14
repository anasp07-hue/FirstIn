"""The optional paid provider (spec FR-27). A stub until Stage 11.

Choosing it already works for everything that exists today, because embeddings always stay
local: `embed` hands the texts to the local embedder it was given. Only `generate_json` waits
for Stage 11 (the Anthropic SDK, your ANTHROPIC_API_KEY, and cost tracking).
"""

from collections.abc import Sequence

from pydantic import BaseModel

from app.llm.base import Embedder, LLMError


class ClaudeProvider:
    name = "claude"
    model = "claude (not built yet)"  # Stage 11 reads the model name from .env

    def __init__(self, embedder: Embedder) -> None:
        self._embedder = embedder
        self.embed_model = embedder.embed_model

    def generate_json[T: BaseModel](
        self,
        system: str,
        user: str,
        schema: type[T],
        *,
        purpose: str,
        max_tokens: int = 2048,
        think: bool = False,
    ) -> T:
        raise LLMError(
            "Claude generation isn't built yet (Stage 11). Set LLM_PROVIDER=ollama in .env."
        )

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return self._embedder.embed(texts)  # logged by the local embedder as provider "ollama"

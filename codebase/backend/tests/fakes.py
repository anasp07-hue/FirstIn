"""Stand-ins for the LLM layer, so no test needs Ollama (ADR 0015).

They satisfy the same protocols as the real providers (`Embedder`, `LLMProvider`, `CallLog`), so
the code under test can't tell the difference. That's what dependency inversion buys.
"""

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel

from app.llm import CallRecord, EmbeddingError, LLMError

VOCAB = ["python", "sql", "docker", "kafka", "go", "design"]


class FakeProvider:
    """Embeds as bag-of-words counts over a tiny vocabulary (deterministic, and similar texts
    come out similar) and answers `generate_json` from canned replies keyed by purpose."""

    name = "fake"
    model = "fake-gen"

    def __init__(
        self, embed_model: str = "fake-embed", replies: dict[str, dict[str, Any]] | None = None
    ) -> None:
        self.embed_model = embed_model
        self.replies = replies or {}
        self.calls: list[list[str]] = []  # texts per embed call
        self.prompts: list[tuple[str, str, str]] = []  # (purpose, system, user) per generate call
        self.thought: list[bool] = []  # `think` per generate call

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [[float(t.lower().count(w)) for w in VOCAB] for t in texts]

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
        self.prompts.append((purpose, system, user))
        self.thought.append(think)
        if purpose not in self.replies:  # like a model that can't be reached
            raise LLMError(f"no canned reply for {purpose}")
        return schema.model_validate(self.replies[purpose])


class DownEmbedder:
    """What scoring sees when Ollama isn't running."""

    embed_model = "fake-embed"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        raise EmbeddingError("Ollama isn't running (start it with `ollama serve`)")


class ListCallLog:
    def __init__(self) -> None:
        self.calls: list[CallRecord] = []

    def record(self, call: CallRecord) -> None:
        self.calls.append(call)

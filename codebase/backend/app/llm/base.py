"""The interfaces the rest of the app depends on (spec FR-26), and the errors they raise.

Scoring, and later tailoring, never import a concrete provider. They ask for "something that can
embed" (`Embedder`) or "something that can embed and answer in JSON" (`LLMProvider`), and the
caller hands one in. That's *dependency inversion*: the high-level code and the Ollama HTTP code
both depend on these small protocols, not on each other, so swapping Ollama for Claude, or for a
fake in tests, changes no scoring code. `app/llm/factory.py` is the one place that picks a class.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel


class LLMError(Exception):
    """The model couldn't be used; the message says why and how to fix it."""


class EmbeddingError(LLMError):
    """Embeddings aren't available. Scoring catches this and carries on without them."""


class LLMOutputError(LLMError):
    """The model answered, but not with usable JSON (cut off, or wrong shape twice)."""


class Embedder(Protocol):
    embed_model: str  # part of the embedding cache key, so a different model re-embeds

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """One vector per text, in order."""
        ...


class LLMProvider(Embedder, Protocol):
    name: str  # "ollama" | "claude"; stored on each LLMCall row
    model: str  # the generation model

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
        """Ask the model for JSON shaped like `schema` and return it validated.

        `purpose` says what the call is for ("job_type", "tailor", ...) and is logged with it.
        `think` lets the model reason before answering: better at following several rules at
        once, but slower, and the reasoning counts toward `max_tokens`. Never logged or returned.
        Raises LLMError (LLMOutputError if the reply is unusable).
        """
        ...


@dataclass(frozen=True)
class CallRecord:
    """One request sent to a model (spec FR-28). Never holds prompt or reply text."""

    provider: str
    model: str
    operation: Literal["generate", "embed"]
    purpose: str
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None  # None: local and free. Claude fills it in Stage 11.
    error: str | None = None  # None: the model answered usefully


class CallLog(Protocol):
    def record(self, call: CallRecord) -> None: ...

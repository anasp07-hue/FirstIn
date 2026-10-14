"""The local, free provider: Ollama's HTTP API on this machine (spec FR-27, ADR 0003).

- `generate_json` uses /api/chat with *structured output*: the reply schema goes in `format`, and
  Ollama only lets the model produce text that fits it. The reply is still validated, and asked
  for once more if it doesn't fit (a schema can't say everything a Pydantic validator checks).
- `embed` uses /api/embed.

Every request writes one CallRecord (a retry is another request, so another record). Failures
that retrying can't fix (Ollama not running, model not pulled, bad request) fail at once with
the command that fixes them.
"""

import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ValidationError

from app.llm.base import CallLog, CallRecord, EmbeddingError, LLMError, LLMOutputError

# 127.0.0.1, not localhost: on macOS "localhost" can resolve to ::1 first, which Ollama
# doesn't listen on by default. Embeddings and local generation never leave this machine.
OLLAMA_URL = "http://127.0.0.1:11434"
# With stream=false the read timeout covers the whole reply. The first call also loads the
# model into memory, which takes 10-30 s for qwen3:14b.
EMBED_TIMEOUT = httpx.Timeout(connect=3.0, read=120.0, write=10.0, pool=5.0)
GENERATE_TIMEOUT = httpx.Timeout(connect=3.0, read=300.0, write=10.0, pool=5.0)
RETRIES = 2
# Ollama's default context is small and it silently drops the start of a longer prompt (the
# system prompt first). Bigger costs RAM; Stage 8 sizes it for a resume plus a job description.
CONTEXT_TOKENS = 8192
THINKING = re.compile(r"^\s*<think>.*?</think>\s*", re.DOTALL)
ERROR_CHARS = 300
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
# Error types whose message is ours or Pydantic's. Others (a custom validator's ValueError)
# may quote the reply in their message, so only their type is kept.
SAFE_MESSAGES = ("json_", "missing", "literal_error", "enum", "too_", "less_than", "greater_than")
NO_REASON = "no reason given"

Operation = Literal["generate", "embed"]


@dataclass
class _Reply:
    data: dict[str, Any]
    latency_ms: int


class OllamaProvider:
    name = "ollama"

    def __init__(
        self,
        model: str,
        embed_model: str,
        *,
        log: CallLog,
        base_url: str = OLLAMA_URL,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.model = model
        self.embed_model = embed_model
        self._log = log
        if httpx.URL(base_url).host not in LOOPBACK:
            raise ValueError(f"Ollama must be on this machine, not {base_url} (ADR 0003)")
        # trust_env=False: httpx would otherwise send even 127.0.0.1 traffic through
        # HTTP_PROXY / the macOS system proxy, and these requests carry your resume.
        self._client = httpx.Client(base_url=base_url, transport=transport, trust_env=False)
        self._sleep = sleep
        self._clock = clock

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
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        for attempt in range(2):  # the first answer, then one re-ask
            body = {
                "model": self.model,
                "messages": messages,
                "format": schema.model_json_schema(),
                "stream": False,
                # qwen3 can reason before answering. Off by default: slow, and most JSON calls are
                # simple. The reasoning comes back in message.thinking, which is never read.
                "think": think,
                "options": {
                    "temperature": 0,
                    "num_predict": max_tokens,
                    "num_ctx": CONTEXT_TOKENS,
                },
            }
            reply = self._send("generate", purpose, "/api/chat", body, GENERATE_TIMEOUT, LLMError)
            prompt_tokens = _count(reply.data, "prompt_eval_count")
            if prompt_tokens is not None and prompt_tokens + max_tokens > CONTEXT_TOKENS:
                # Ollama makes room by silently dropping the prompt's start: the system prompt,
                # with its rules about untrusted text. Callers size prompts to stay well clear;
                # this catches what their estimates missed (non-English text costs more tokens).
                self._record("generate", purpose, reply, "prompt too long for the context")
                raise LLMOutputError(
                    f"the prompt ({prompt_tokens} tokens) and a {max_tokens}-token reply don't "
                    f"fit {self.model}'s {CONTEXT_TOKENS}-token context"
                )
            if reply.data.get("done_reason") == "length":
                # The same request would be cut off at the same place, so don't re-ask.
                self._record("generate", purpose, reply, "reply cut off at max_tokens")
                raise LLMOutputError(f"{self.model}'s reply was cut off at {max_tokens} tokens")
            content = _content(reply.data)
            try:
                result = schema.model_validate_json(content)
            except ValidationError as error:
                problem = _describe(error)
                self._record("generate", purpose, reply, f"reply didn't fit the schema: {problem}")
                if attempt == 1:
                    raise LLMOutputError(
                        f"{self.model} didn't answer in the expected shape: {problem}"
                    ) from None
                messages = [
                    *messages,
                    {"role": "assistant", "content": content},
                    {
                        "role": "user",
                        "content": f"That reply didn't match the schema ({problem}). "
                        "Reply with corrected JSON only.",
                    },
                ]
            else:
                self._record("generate", purpose, reply)
                return result
        raise AssertionError("unreachable")

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        body = {"model": self.embed_model, "input": list(texts)}
        reply = self._send("embed", "embed", "/api/embed", body, EMBED_TIMEOUT, EmbeddingError)
        vectors = reply.data.get("embeddings")
        problem = None
        if not isinstance(vectors, list):
            problem = "Ollama sent an unexpected embeddings response"
        elif len(vectors) != len(texts):
            problem = "Ollama returned the wrong number of embeddings"
        if problem:
            self._record("embed", "embed", reply, problem)
            raise EmbeddingError(problem)
        try:
            result = [[float(x) for x in vector] for vector in vectors]
        except (TypeError, ValueError):
            problem = "Ollama sent an unexpected embeddings response"
            self._record("embed", "embed", reply, problem)
            raise EmbeddingError(problem) from None
        self._record("embed", "embed", reply)
        return result

    def _send(
        self,
        operation: Operation,
        purpose: str,
        path: str,
        body: dict[str, Any],
        timeout: httpx.Timeout,
        error_type: type[LLMError],
    ) -> _Reply:
        """POST with retries and return the JSON reply. Logs each failed attempt; the caller
        logs the successful one once it knows whether the reply was usable."""
        model = body["model"]
        for attempt in range(RETRIES + 1):
            start = self._clock()
            try:
                response = self._client.post(path, json=body, timeout=timeout)
            except httpx.ConnectError:
                message = "Ollama isn't running (start it with `ollama serve`)"
                self._fail(operation, purpose, start, message)
                raise error_type(message) from None
            except httpx.TransportError as error:  # timeouts, dropped connections
                message = f"Ollama didn't answer: {type(error).__name__}"
                self._fail(operation, purpose, start, message)
                # A generation read timeout already waited minutes; three of them is too long.
                # An embed timeout is usually the model loading, so it's worth another try.
                give_up = operation == "generate" and isinstance(error, httpx.ReadTimeout)
                if give_up or attempt == RETRIES:
                    raise error_type(message) from None
            else:
                status = response.status_code
                if status == 404 and _ollama_error(response) == NO_REASON:
                    # Ollama explains a missing model in JSON; a bare 404 means no such endpoint.
                    message = f"Ollama has no {path}; update it (https://ollama.com/download)"
                    self._fail(operation, purpose, start, message)
                    raise error_type(message)
                if status == 404:
                    message = f"model {model} not found (`ollama pull {model}`)"
                    self._fail(operation, purpose, start, message)
                    raise error_type(message)
                if 400 <= status < 500:
                    reason = _ollama_error(response)
                    message = f"Ollama refused the request (HTTP {status}): {reason}"
                    self._fail(operation, purpose, start, message)
                    raise error_type(message)
                if status < 400:
                    try:
                        data = response.json()
                    except ValueError:
                        data = None
                    if not isinstance(data, dict):
                        message = "Ollama sent a reply that isn't JSON"
                        self._fail(operation, purpose, start, message)
                        raise error_type(message)
                    return _Reply(data, self._elapsed_ms(start))
                message = f"Ollama failed with HTTP {status}"
                self._fail(operation, purpose, start, message)
                if attempt == RETRIES:
                    raise error_type(message)
            self._sleep(2.0**attempt)
        raise AssertionError("unreachable")

    def _elapsed_ms(self, start: float) -> int:
        return round((self._clock() - start) * 1000)

    def _fail(self, operation: Operation, purpose: str, start: float, error: str) -> None:
        self._record(operation, purpose, _Reply({}, self._elapsed_ms(start)), error)

    def _record(
        self, operation: Operation, purpose: str, reply: _Reply, error: str | None = None
    ) -> None:
        self._log.record(
            CallRecord(
                provider=self.name,
                model=self.model if operation == "generate" else self.embed_model,
                operation=operation,
                purpose=purpose,
                latency_ms=reply.latency_ms,
                input_tokens=_count(reply.data, "prompt_eval_count"),
                output_tokens=_count(reply.data, "eval_count"),
                error=error[:ERROR_CHARS] if error else None,
            )
        )


def _content(data: dict[str, Any]) -> str:
    message = data.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    # `think: false` should prevent a <think> block; older Ollama versions ignore it.
    return THINKING.sub("", content) if isinstance(content, str) else ""


def _describe(error: ValidationError) -> str:
    # include_input=False: the input is the model's reply, which can quote the resume.
    problems = "; ".join(
        f"{'.'.join(map(str, e['loc'])) or 'reply'}: "
        + (e["msg"] if e["type"].startswith(SAFE_MESSAGES) else e["type"])
        for e in error.errors(include_input=False)
    )
    return problems[:ERROR_CHARS]


def _ollama_error(response: httpx.Response) -> str:
    try:
        message = response.json().get("error")
    except (ValueError, AttributeError):
        message = None
    return str(message)[:ERROR_CHARS] if message else NO_REASON


def _count(data: dict[str, Any], key: str) -> int | None:
    value = data.get(key)
    return value if isinstance(value, int) else None

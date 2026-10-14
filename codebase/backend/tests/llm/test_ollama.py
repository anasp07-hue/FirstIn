"""OllamaProvider against a fake transport: the requests it sends, retries, errors, and logging."""

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, Field

from app.llm import EmbeddingError, LLMError, LLMOutputError
from app.llm.ollama import OllamaProvider
from tests.fakes import ListCallLog

Handler = Callable[[httpx.Request], httpx.Response]


class Verdict(BaseModel):
    job_type: str
    confidence: float = Field(ge=0, le=1)


class Clock:
    """Each reading is 0.25 s after the last, so every request appears to take 250 ms."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        self.now += 0.25
        return self.now


def provider(handler: Handler, log: ListCallLog | None = None) -> OllamaProvider:
    return OllamaProvider(
        "qwen3:14b",
        "nomic-embed-text",
        log=log if log is not None else ListCallLog(),
        transport=httpx.MockTransport(handler),
        sleep=lambda _: None,
        clock=Clock(),
    )


def chat_reply(content: str, **extra: Any) -> httpx.Response:
    body = {
        "message": {"role": "assistant", "content": content},
        "done_reason": "stop",
        "prompt_eval_count": 120,
        "eval_count": 15,
        **extra,
    }
    return httpx.Response(200, json=body)


GOOD = '{"job_type": "internship", "confidence": 0.9}'
MISSING_MODEL = httpx.Response(404, json={"error": 'model "x" not found, try pulling it first'})


def ask(llm: OllamaProvider) -> Verdict:
    return llm.generate_json("system text", "user text", Verdict, purpose="job_type")


# --- generate_json ---


def test_generate_sends_the_schema_and_returns_a_typed_result() -> None:
    seen: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return chat_reply(GOOD)

    assert ask(provider(handle)) == Verdict(job_type="internship", confidence=0.9)
    [body] = seen
    assert body["model"] == "qwen3:14b"
    assert body["format"] == Verdict.model_json_schema()
    assert body["messages"] == [
        {"role": "system", "content": "system text"},
        {"role": "user", "content": "user text"},
    ]
    assert body["stream"] is False and body["think"] is False
    assert body["options"]["temperature"] == 0
    assert body["options"]["num_predict"] == 2048


def test_thinking_is_off_unless_asked_for() -> None:
    sent: list[bool] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content)["think"])
        return chat_reply(GOOD, thinking="Internship, because the title says so.")

    llm = provider(handler)
    ask(llm)
    assert llm.generate_json("s", "u", Verdict, purpose="t", think=True).job_type == "internship"
    assert sent == [False, True]


def test_generate_strips_a_thinking_block() -> None:
    reply = chat_reply("<think>\nhmm, an intern role\n</think>\n" + GOOD)
    assert ask(provider(lambda _: reply)).job_type == "internship"


def test_a_wrong_shape_is_asked_again_once() -> None:
    bodies: list[dict[str, Any]] = []
    answers = iter([chat_reply('{"job_type": "internship", "confidence": 7}'), chat_reply(GOOD)])

    def handle(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return next(answers)

    log = ListCallLog()
    assert ask(provider(handle, log)).confidence == 0.9
    retry = bodies[1]["messages"]
    assert retry[2]["role"] == "assistant"  # its own bad reply, then what was wrong with it
    assert "confidence" in retry[3]["content"]
    assert [call.error is None for call in log.calls] == [False, True]


def test_a_wrong_shape_twice_is_an_output_error() -> None:
    log = ListCallLog()
    with pytest.raises(LLMOutputError, match="expected shape"):
        ask(provider(lambda _: chat_reply("not json"), log))
    assert len(log.calls) == 2


def test_a_cut_off_reply_is_not_retried() -> None:
    log = ListCallLog()
    with pytest.raises(LLMOutputError, match="cut off"):
        ask(provider(lambda _: chat_reply('{"job_ty', done_reason="length"), log))
    assert len(log.calls) == 1


def test_a_prompt_that_may_have_been_cut_is_refused() -> None:
    # 8000 + 2048 > 8192: Ollama may have dropped the start (the system prompt) to make room.
    log = ListCallLog()
    with pytest.raises(LLMOutputError, match="don't fit"):
        ask(provider(lambda _: chat_reply(GOOD, prompt_eval_count=8000), log))
    assert [c.error for c in log.calls] == ["prompt too long for the context"]
    assert ask(provider(lambda _: chat_reply(GOOD, prompt_eval_count=6000))).job_type


def test_a_generation_read_timeout_is_not_retried() -> None:
    calls = 0

    def slow(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("timed out")

    with pytest.raises(LLMError, match="didn't answer"):
        ask(provider(slow))
    assert calls == 1


def test_server_errors_are_retried() -> None:
    answers = iter([httpx.Response(503), httpx.Response(500), chat_reply(GOOD)])
    log = ListCallLog()
    assert ask(provider(lambda _: next(answers), log)).job_type == "internship"
    assert [call.error for call in log.calls] == [
        "Ollama failed with HTTP 503",
        "Ollama failed with HTTP 500",
        None,
    ]


def test_a_bad_request_shows_ollamas_reason() -> None:
    reply = httpx.Response(400, json={"error": "invalid format"})
    with pytest.raises(LLMError, match="HTTP 400.*invalid format"):
        ask(provider(lambda _: reply))


def test_generate_errors_are_not_embedding_errors() -> None:
    # Scoring catches EmbeddingError and carries on; a generation failure must not be mistaken
    # for one.
    with pytest.raises(LLMError) as raised:
        ask(provider(lambda _: MISSING_MODEL))
    assert not isinstance(raised.value, EmbeddingError)
    assert "ollama pull qwen3:14b" in str(raised.value)


# --- logging ---


def test_each_call_records_latency_and_tokens_but_no_text() -> None:
    log = ListCallLog()
    ask(provider(lambda _: chat_reply(GOOD), log))
    [call] = log.calls
    assert (call.provider, call.model, call.operation, call.purpose) == (
        "ollama",
        "qwen3:14b",
        "generate",
        "job_type",
    )
    assert (call.latency_ms, call.input_tokens, call.output_tokens) == (250, 120, 15)
    assert call.cost_usd is None and call.error is None
    assert "user text" not in repr(call) and "internship" not in repr(call)


def test_a_schema_error_record_does_not_quote_the_reply() -> None:
    log = ListCallLog()
    secret = '{"job_type": "Jordan Example, 555-0100", "confidence": 9}'
    with pytest.raises(LLMOutputError):
        ask(provider(lambda _: chat_reply(secret), log))
    assert all("555-0100" not in (call.error or "") for call in log.calls)


def test_missing_token_counts_are_stored_as_unknown() -> None:
    reply = httpx.Response(200, json={"message": {"content": GOOD}, "done_reason": "stop"})
    log = ListCallLog()
    ask(provider(lambda _: reply, log))
    assert (log.calls[0].input_tokens, log.calls[0].output_tokens) == (None, None)


# --- embed ---


def test_embed_sends_model_and_texts() -> None:
    seen: list[dict[str, object]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"embeddings": [[1, 2], [3, 4]], "prompt_eval_count": 9})

    log = ListCallLog()
    assert provider(handle, log).embed(["a", "b"]) == [[1.0, 2.0], [3.0, 4.0]]
    assert seen == [{"model": "nomic-embed-text", "input": ["a", "b"]}]
    [call] = log.calls
    assert (call.operation, call.model, call.input_tokens) == ("embed", "nomic-embed-text", 9)


def test_embedding_nothing_sends_nothing() -> None:
    log = ListCallLog()
    assert provider(lambda _: httpx.Response(500), log).embed([]) == []
    assert log.calls == []


def test_embed_retries_server_errors_and_timeouts() -> None:
    answers: list[httpx.Response | Exception] = [
        httpx.Response(503),
        httpx.ReadTimeout("loading the model"),
        httpx.Response(200, json={"embeddings": [[1.0]]}),
    ]

    def handle(request: httpx.Request) -> httpx.Response:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert provider(handle).embed(["a"]) == [[1.0]]


def test_embed_explains_failures() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    def embeddings(vectors: object) -> Handler:
        return lambda _: httpx.Response(200, json={"embeddings": vectors})

    with pytest.raises(EmbeddingError, match="ollama serve"):
        provider(refuse).embed(["a"])
    with pytest.raises(EmbeddingError, match="ollama pull nomic-embed-text"):
        provider(lambda _: MISSING_MODEL).embed(["a"])
    with pytest.raises(EmbeddingError, match="update it"):  # an Ollama too old for /api/embed
        provider(lambda _: httpx.Response(404, text="404 page not found")).embed(["a"])
    with pytest.raises(EmbeddingError, match="wrong number"):
        provider(embeddings([])).embed(["a"])
    with pytest.raises(EmbeddingError, match="unexpected"):
        provider(embeddings([["x"]])).embed(["a"])
    with pytest.raises(EmbeddingError, match="HTTP 500"):
        provider(lambda _: httpx.Response(500)).embed(["a"])


def test_a_failed_request_is_logged_with_its_error() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    log = ListCallLog()
    with pytest.raises(EmbeddingError):
        provider(refuse, log).embed(["a"])
    [call] = log.calls
    assert call.error is not None and "ollama serve" in call.error


# --- staying on this machine ---


def test_proxy_settings_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    # httpx would route even 127.0.0.1 through HTTP_PROXY or the macOS system proxy.
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:8080")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.example:8080")
    llm = OllamaProvider("qwen3:14b", "nomic-embed-text", log=ListCallLog())
    assert llm._client.trust_env is False
    assert not llm._client._mounts  # no proxy routes were set up


def test_only_a_local_ollama_is_allowed() -> None:
    with pytest.raises(ValueError, match="this machine"):
        OllamaProvider("m", "e", log=ListCallLog(), base_url="http://ollama.example:11434")


def test_a_custom_validator_message_is_not_logged() -> None:
    from pydantic import field_validator

    class Checked(BaseModel):
        skill: str

        @field_validator("skill")
        @classmethod
        def _known(cls, value: str) -> str:
            raise ValueError(f"unknown skill {value}")  # quotes the reply

    log = ListCallLog()
    reply = chat_reply('{"skill": "Jordan Example 555-0100"}')
    llm = provider(lambda _: reply, log)
    with pytest.raises(LLMOutputError):
        llm.generate_json("s", "u", Checked, purpose="test")
    assert all("555-0100" not in (call.error or "") for call in log.calls)
    assert "value_error" in (log.calls[0].error or "")

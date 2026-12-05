# 0015. LLM provider layer: one interface, local by default, every call logged

Date: 2026-10-07
Status: Accepted; the Claude stub, `LLM_PROVIDER` and `cost_usd` were removed on 2026-12-05 (ADR 0032)

## Context
Stage 7 needs one way to call a language model for structured output (the job-type classifier and similar
listings follow-ups, tailoring in Stage 8) and to embed text (scoring, Stage 4b). The default must be local
and free (ADR 0003); Claude is optional and arrives in Stage 11. Embeddings must stay local whichever
provider is chosen. Scoring built its own `OllamaEmbedder`, so a test reached the real Ollama and failed
whenever it wasn't running. Spec FR-28 asks for per-call latency and tokens, and spec §8 puts `LLM_PROVIDER`,
`OLLAMA_MODEL` and `EMBED_MODEL` in `.env`, which no code read yet.

## Decision
- **`app/llm/` holds the interface.** `LLMProvider` has `generate_json(system, user, schema, *, purpose,
  max_tokens) -> schema instance` and `embed(texts)`. `schema` is a Pydantic model class: its JSON schema
  goes to the model and the reply is validated into it. Scoring depends only on the narrower `Embedder`
  protocol (`embed_model`, `embed`).
- **Dependency inversion.** Callers receive a provider; they never construct one. `build_provider(settings,
  call_log)` in `app/llm/factory.py` is the only place that names concrete classes (the composition root).
  The CLIs build it in `main()`, the API in its lifespan (`app.state.llm`, handed out by `get_llm`).
- **`OllamaProvider`** calls `/api/chat` with the schema as `format` (structured output), `think: false`,
  temperature 0, `num_predict = max_tokens` and `num_ctx = 8192`, and strips a leading `<think>` block in case
  an older Ollama ignores `think`. It talks to `127.0.0.1:11434` (not `localhost`, which macOS may resolve to
  `::1`), refuses a non-loopback address, and ignores proxy settings (`trust_env=False`): httpx otherwise
  sends even loopback traffic through `HTTP_PROXY` or the macOS system proxy, and these requests carry the
  resume.
  - Retries: 5xx twice with backoff, embed timeouts twice (usually the model loading). A generation read
    timeout (300 s) is not retried. Not running, model not pulled, and other 4xx fail at once with the fix.
  - A reply that doesn't validate is asked for once more, with the validation error; a second failure, or
    a reply cut off at `max_tokens`, raises `LLMOutputError`.
  - Errors are `LLMError`; embedding failures are its subclass `EmbeddingError`, which scoring already
    catches to score without the semantic part.
- **`ClaudeProvider` is a stub.** `embed` delegates to the local `OllamaProvider`; `generate_json` raises
  `LLMError` pointing to Stage 11. No `anthropic` dependency yet. Choosing it doesn't fail at startup,
  because nothing that exists today needs generation.
- **Settings come from `.env`** through pydantic-settings (`app/settings.py`): shell environment > `.env` >
  defaults; blank values mean the default; an unknown `LLM_PROVIDER` is a `ConfigError` at startup.
  `EMBED_MODEL` lives only in `.env`: `scoring.embed_model` is removed from `config.yaml`, and an old config
  that still sets it gets an error saying where it moved. The embed model is part of the score's
  `config_version`, so changing it re-scores.
- **Every request to a model writes one `llm_call` row** (provider, model, operation, purpose, latency,
  tokens, cost, error) through an injected `CallLog`. A retry or a re-ask is another request, so another row.
  Embedding cache hits make no request and no row. No prompt or reply text is stored, and validation errors
  are logged without their input, because both can quote the resume. A custom validator's message can quote
  the reply too, so only its error type is logged. `DbCallLog` writes in its own short
  session and only warns on a database error, so logging never breaks the call.
- **Tests never touch Ollama.** They use `tests/fakes.py` (`FakeProvider`, `DownEmbedder`, `ListCallLog`);
  an autouse fixture makes real httpx transports raise and ignores the developer's `.env`.
  `uv run python -m app.llm check` is the one live check: a tiny JSON request and an embedding, with the
  logged calls printed.

## Alternatives considered
- **Separate generation and embedding selection (two factories).** A cleaner split with no delegation, but
  it departs from FR-26 and gives callers two objects to pass around.
- **A JSON-schema dict in, a dict out.** No Pydantic coupling, but untyped results and a second validator.
- **A logging decorator around providers.** Keeps providers free of logging, but every provider would have
  to return its token counts alongside the result.
- **python-dotenv + `os.environ`.** Equally simple, but hand-written precedence and validation.
- **`EMBED_MODEL` in `.env` overriding `config.yaml`.** No breaking change, but two places to look.
- **A configurable Ollama URL now.** Not needed until Docker (Stage 15), and it widens the "always local"
  guarantee.

## Consequences
- Switching provider is an `.env` change (restart the API to pick it up); tests pass with Ollama off.
- Existing configs must drop `scoring.embed_model`, and every score is recomputed once after upgrading
  (embeddings stay cached, so it takes under a second for the current pool).
- Callers must not hold a database write transaction open across a model call: SQLite has one writer, and
  the call log would wait for it (5 s, then the row is dropped with a warning).
- `llm_call` grows with use; pruning belongs to Stage 10. Stage 11 adds `CLAUDE_MODEL`, the API key,
  `cost_usd` and a running total. Stage 8 must size `num_ctx` for a resume plus a job description, and
  delimit the untrusted job text in its prompts (the provider doesn't).
- Needs a recent Ollama for schema `format` and `think` (checked on 0.32 with qwen3:14b and dolphin3).

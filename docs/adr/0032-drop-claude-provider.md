# 0032. Drop the Claude provider

Date: 2026-12-05
Status: Accepted (partly supersedes ADR 0003 and ADR 0015)

## Context
ADR 0003 planned an optional paid `LLM_PROVIDER=claude` for better tailoring, and ADR 0015 built it as
a stub: `ClaudeProvider.embed` handed off to the local embedder and `generate_json` raised an error
pointing to Stage 11. On 2026-12-05 the project became a personal tool and Stage 11 was dropped, so the
stub would never be finished. It, the `LLM_PROVIDER` setting (whose only other value was `claude`),
`ANTHROPIC_API_KEY` in `.env.example`, and the `llm_call.cost_usd` column (always NULL) were code and
schema for a feature that won't exist.

## Decision
- Delete `app/llm/claude.py` and its tests. `build_provider` always returns `OllamaProvider`.
- Remove `LLM_PROVIDER` from `EnvSettings` and `.env.example`, and `ANTHROPIC_API_KEY` from `.env.example`.
  An old `.env` that still sets them is ignored (`extra="ignore"`).
- Drop `llm_call.cost_usd` and `CallRecord.cost_usd` (migration 0010; no data lost).
- Keep the `LLMProvider`/`Embedder` protocols and `build_provider`: scoring and tailoring still depend
  on the interface, and tests hand in fakes through it. `llm_call.provider` stays (always "ollama").

## Alternatives considered
- Keep the stub as a sign that the layer is swappable. The fakes in tests already show that, and a
  setting that only produces an error is misleading.
- Keep `LLM_PROVIDER` with one allowed value. A choice of one is noise.

## Consequences
Everything runs locally and free; nothing in the code can send a resume to a cloud model. Adding a
provider later means adding a class, a setting and a branch in `build_provider` again (an hour's work).
Mentions of Stage 11 in ADRs 0016, 0020, 0023 and 0024 are now history, not plans.

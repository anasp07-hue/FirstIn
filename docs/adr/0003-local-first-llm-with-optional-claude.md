# 0003. Local-first LLM with optional Claude

Date: 2026-09-27
Status: Accepted; the optional Claude provider was dropped on 2026-12-05 (ADR 0032)

## Context
Scoring needs embeddings and tailoring needs text generation. The tool must cost $0 by default, keep
resumes private, and run on other people's Macs with different amounts of RAM. Some users may prefer
better output quality and be willing to pay.

## Decision
- Default `LLM_PROVIDER=ollama`: `qwen3:14b` for generation (smaller Qwen models on Macs with less RAM)
  and `nomic-embed-text` for embeddings, both running locally through Ollama.
- Optional `LLM_PROVIDER=claude` using the user's own `ANTHROPIC_API_KEY`, billed per use, with tokens
  and cost logged for every call.
- Both sit behind one `LLMProvider` interface, so the rest of the code doesn't care which is used.
- Embeddings always stay local, whichever provider is selected.

## Alternatives considered
- Cloud LLM only — best quality and easy setup, but costs money and sends resumes off the machine.
- Local only — simplest, but no path to higher-quality tailoring for users who want it.

## Consequences
Free and private by default, but local generation is slower and less capable, so outputs need schema
validation and a code-enforced fabrication check. Users need Ollama and ~9 GB of disk for the default
model. The provider interface adds one layer of abstraction that must be kept small.

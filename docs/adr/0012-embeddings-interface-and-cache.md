# 0012. Embeddings: interface, cache and rescaling

Date: 2026-10-01
Status: Accepted (the similarity band is tuned in 4c). Stage 7: `Embedder` moved to `app/llm`, and the embed model to `EMBED_MODEL` in `.env` (ADR 0015)

## Context
The semantic part of the match score (spec FR-10) compares the resume with each job using embeddings from
`nomic-embed-text` via Ollama. Embedding is the slow step (about 0.1 s per job), the inputs rarely change, and
Ollama may not be running. Embeddings must stay local (ADR 0003).

## Decision
- **Interface:** a small `Embedder` protocol, `embed(texts) -> vectors`, which is spec FR-26's `embed`.
  `OllamaEmbedder` (httpx, timeouts, 2 retries on 5xx/timeouts, clear errors for "not running" and
  "model missing") is the real one; tests use a fake. Scoring depends on the protocol, so Stage 7 can move
  it under `LLMProvider` without touching scoring.
- **Cache:** table `embedding(content_hash, model, vector JSON)`, unique on hash + model. The hash covers the
  exact text sent, task prefix included, so a changed job, prefix or model re-embeds and nothing else does.
  Only cache misses reach Ollama, in batches of 16, committed per batch.
- **What is embedded:** the resume (summary, experience, projects, skills) with the `search_query:` prefix,
  each job (title, company, description) with `search_document:`. Text is truncated to 6,000 characters
  (inside the model's context) rather than chunked.
- **Rescale:** `clamp((cosine - floor) / (ceiling - floor))`, floor 0.40 and ceiling 0.80 in `config.yaml`.
- **Failure mode:** on `EmbeddingError` the run scores without the semantic part, prints one line saying
  why, and never fails an ingest. Those scores are redone automatically once embeddings work.
- **Model setting:** `scoring.embed_model` in `config.yaml`. Spec §8 names `EMBED_MODEL` in `.env`, but no
  code reads `.env` yet; Stage 7 adds that and may let the environment override this setting.

## Alternatives considered
- **Re-embed on every run:** simple, but about 20 s for 225 jobs each time; the cache makes reruns about 3 s.
- **Vectors on the `job` row:** ties the cache to one table and one model, and the resume vector has no home.
- **A vector database / packed binary floats:** faster at scale, harder to inspect; JSON in SQLite is enough
  for thousands of jobs (about 3 KB each).
- **Chunking long descriptions:** better coverage of long listings, more calls and a pooling rule to pick.
  Revisit if 4c shows long listings scoring badly.
- **Raw cosine as the score:** compresses every job into a narrow band, so weights would barely matter.

## Consequences
First scoring of a large batch takes minutes; later runs are fast. Old vectors stay in the table after a job
or resume changes (small, and they are cheap to prune later). Scores depend on a model that can be missing,
which the "left out and rescaled" rule absorbs.

---
name: explain-concept
description: Teach a software or systems-design concept using auto-job's own code as the example. Use when the user asks "what is X", "why do we do X", "explain X", or seems unsure about a concept that came up while building (idempotency, embeddings, migrations, queues, caching, REST, etc.).
---

# Explain a concept

1. One-sentence plain-English definition, no jargon.
2. **Why it matters here:** point to the exact place in auto-job where it shows up (`file:line`), or where it
   will show up in a later roadmap stage if not built yet.
3. A tiny concrete example — ideally a before/after of what goes wrong without it (e.g. running ingest twice
   without idempotency creates duplicate jobs).
4. The trade-off: when you'd *not* use it, or what it costs.
5. How it's used in real companies at larger scale (one or two sentences) — connects the project to industry practice.
6. End with one short question the user can answer to check their understanding. Keep the whole thing brief;
   offer to go deeper (or use the `teacher` skill) rather than dumping everything at once.

---
name: write-adr
description: Record an architecture decision for auto-job as an ADR in docs/adr/. Use when a significant design choice is made (database, library, algorithm, data model, API shape, packaging) or the user asks to document a decision.
---

# Write an ADR

1. Find the next number: list `docs/adr/` and increment (4 digits, e.g. `0005`).
2. Create `docs/adr/NNNN-short-kebab-title.md`:

```markdown
# NNNN. Title in plain words

Date: YYYY-MM-DD
Status: Accepted   (or Proposed / Superseded by NNNN)

## Context
What problem or force led to this decision? What constraints matter (cost, local-first, learning goal,
others running it on their Macs)?

## Decision
What we chose, stated directly.

## Alternatives considered
- Option — why not (one or two lines each).

## Consequences
What becomes easier, what becomes harder, and what would make us revisit this.
```

3. Keep it under a page and specific to this project. If it replaces an older ADR, mark the old one
   "Superseded by NNNN".
4. Tell the user in one sentence what was recorded and why it matters.

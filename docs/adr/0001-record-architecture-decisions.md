# 0001. Record architecture decisions

Date: 2026-09-27
Status: Accepted

## Context
auto-job is built in stages and is also a learning project in systems design. Decisions made early (stack,
data model, LLM provider) shape everything later, and the reasons are easy to forget. Other people will
clone the repo and need to understand why it is built this way.

## Decision
Record every significant architectural decision as an Architecture Decision Record (ADR) in `docs/adr/`,
numbered `NNNN-short-title.md`, using the sections Context / Decision / Alternatives considered /
Consequences. ADRs are never edited to change a decision; a new ADR supersedes the old one.

## Alternatives considered
- Notes in the README or spec — mixes "what" with "why", and the history of changed decisions is lost.
- No written record — cheapest now, but reasons get forgotten and decisions get re-argued.

## Consequences
Each significant decision costs a few minutes of writing. In return there is a readable history of the
design and the trade-offs behind it, which is also study material. Revisit if ADRs become busywork for
trivial choices — only significant decisions need one.

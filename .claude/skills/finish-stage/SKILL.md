---
name: finish-stage
description: Wrap up the current auto-job roadmap stage — verify acceptance criteria, review, document, commit. Use when the user says a stage or sub-step is done, or asks "are we done with this stage?".
---

# Finish the current stage

1. Re-read the stage's **Done when** criteria in `spec.md` and check each one for real (run commands,
   tests, the app). Report each as ✅/❌ with evidence. Stop here if any fail.
2. Run tests and lint: `cd codebase/backend && uv run pytest && uv run ruff check .`; frontend `npm run lint` and
   type-check if the stage touched it.
3. Run `/code-review` on the changes and fix confirmed issues.
4. If the stage touched scraping, LLM prompts, file handling, or the API, run the `security-analyst` agent.
5. Check nothing personal or machine-specific was hardcoded (names, paths, companies, keywords).
6. Write ADRs for any significant decisions made (use the `write-adr` skill).
7. Update `CLAUDE.md`: "Current stage", and the Commands section if new commands exist.
8. Give the user a short recap: what was built, the concepts learned, and anything deferred.
9. Offer to commit (and push / open a PR if GitHub is set up) — only after the user agrees.

---
name: next-stage
description: Start the next roadmap stage of auto-job. Use when the user says "next stage", "start stage N", "what's next", or wants to begin new feature work.
---

# Start the next stage

1. Read `CLAUDE.md` → "Current stage" and `spec.md` Part 2 (Roadmap).
2. Confirm the previous stage's "Done when" criteria are actually met (run its tests / checks). If not, say
   what's missing and stop — don't start a new stage on an unfinished one.
3. Show the user the next stage: its name, **Learn** concepts, **Prompt**, and **Done when** criteria.
   If the stage has sub-steps (e.g. 4a/4b/4c), start with only the first.
4. Suggest creating a branch `stage-N-short-name` (once git exists).
5. Work in plan mode: ask the `backend-architect` agent (backend work) or `frontend-designer` agent (UI work)
   for a design, explain it to the user in plain terms, and get approval before writing code.
6. Don't build anything from later stages.

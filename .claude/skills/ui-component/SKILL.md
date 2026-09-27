---
name: ui-component
description: Build or change a dashboard component or page in auto-job's Next.js frontend following the project's design rules. Use for any frontend UI work; for larger design decisions, delegate to the frontend-designer agent.
---

# Build a UI component

1. Read the design rules in `.claude/agents/frontend-designer.md` (the "avoid the AI-generated look" and
   "do this instead" sections) and follow them.
2. Reuse existing components and the CSS variables/tokens before adding new ones. Look in
   `codebase/frontend/components/` first.
3. Server component by default; add `"use client"` only for interactivity (state, handlers).
4. Data types come from the generated API types (`npm run gen:api`), never hand-written duplicates.
5. Every data-driven view implements loading, empty, and error states.
6. Accessibility: semantic elements, labels, visible focus, keyboard support, AA contrast in light and dark.
7. Check it in the browser at a normal laptop width and a narrow width, in light and dark mode (use the
   `run` skill or claude-in-chrome to screenshot), and fix anything misaligned before calling it done.
8. `npm run lint` and type-check pass.

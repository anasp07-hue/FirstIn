---
name: api-endpoint
description: Add or change a FastAPI endpoint in auto-job's backend and keep the frontend types in sync. Use when the dashboard needs new data or an action, or when changing an existing endpoint.
---

# Add or change an API endpoint

1. Check `spec.md` §6 (API). If the endpoint isn't there, add it to the spec first and tell the user.
2. **Schemas:** define Pydantic request/response models in `codebase/backend/app/api/schemas/`. Never return ORM
   (SQLModel table) objects directly — the response model is the public contract.
3. **Logic stays out of routes:** the router validates input, calls a service function, and returns the
   response model. Business logic lives in services (e.g. `app/scoring/`, `app/tailoring/`), which are
   testable without HTTP.
4. **Conventions:** plural resource nouns (`/jobs/{id}`); correct status codes (201 created, 404 not found,
   422 validation); pagination for lists (`page`, `page_size`, return `total`); filters as query params;
   bounded queries (max page size).
5. **Tests:** FastAPI `TestClient` tests for the success path, validation errors, and not-found.
6. **Sync frontend types:** with the backend running, `cd codebase/frontend && npm run gen:api`, then fix any
   TypeScript errors the new types reveal.
7. Check `/docs` shows the endpoint with clear descriptions.

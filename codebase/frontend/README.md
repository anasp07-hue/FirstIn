# auto-job dashboard

Next.js (App Router) + TypeScript + Tailwind. It talks to the backend over HTTP only.

```
cd codebase/backend && uv run fastapi dev app/main.py   # API on http://127.0.0.1:8000
cd codebase/frontend && npm run dev                      # dashboard on http://localhost:3000
```

- `npm run gen:api` regenerates `lib/api/schema.d.ts` from the running backend's `/openapi.json`.
  Run it after any API change and commit the result.
- `NEXT_PUBLIC_API_URL` (see `.env.example`) sets the backend address; the default is `http://127.0.0.1:8000`.
- Checks: `npm run lint`, `npx tsc --noEmit`, `npm run build`.

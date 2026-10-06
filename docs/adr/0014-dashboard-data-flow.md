# 0014. Dashboard data flow: server-rendered reads, client mutations, filters in the URL

Date: 2026-10-06
Status: Accepted

## Context
Stage 6 builds the Next.js dashboard on top of the Stage 5 API (ADR 0013). The frontend may only talk to
the backend over HTTP (ADR 0002), its types must come from the OpenAPI schema rather than be written by
hand, and the backend refuses other hosts and foreign origins. Views (a dashboard plus its filters and
sort) should survive a reload and be bookmarkable (FR-22). It is one user on one machine, so there is no
need for client-side caching or real-time updates.

## Decision
- **Generated types.** `npm run gen:api` runs `openapi-typescript` on the backend's `/openapi.json` and
  writes `lib/api/schema.d.ts` (committed). `openapi-fetch` is typed by those `paths`, so a renamed field
  or endpoint fails `tsc` instead of failing at runtime. `lib/api/types.ts` only aliases generated types.
- **Reads happen in server components.** The layout and pages (`/`, `/d/[id]`, `/jobs/[id]`, `/stats`)
  fetch through `lib/api/data.ts`, which turns every call into a `Result` so a page renders an error panel
  (with the command to start the backend) instead of throwing. React's `cache()` lets the layout and the
  page share one `/dashboards` call per request. The app is `force-dynamic`: nothing is prerendered at
  build time, because the data only exists on the user's machine.
- **Filters, sort, search and page live in the URL.** The toolbar (a client component) writes them with
  `router.replace`; the server page re-renders from `searchParams` and a `Suspense` boundary keyed on the
  query string shows a skeleton meanwhile. `lib/job-query.ts` is the one place that maps between the URL,
  the API query and a dashboard's saved filters.
- **Saved filters.** A dashboard opened with an empty query string is redirected to its saved filters.
  The client always writes `sort` when it changes anything, so "Clear filters" is not undone. Opening a
  dashboard calls `POST /dashboards/{id}/viewed` to reset its "new" count.
- **Writes happen in the browser.** Status, notes, create/edit/delete and refresh call the API directly
  from client components and then `router.refresh()` to re-run the server reads. Status changes are
  optimistic and roll back with a toast if the backend refuses them.
- **The Next server is as local as the API.** It renders pages from the API for whoever asks it, so it
  would bypass the API's host check. It binds to `127.0.0.1` (`next dev/start -H 127.0.0.1`), and
  `proxy.ts` refuses any `Host` other than `localhost` or `127.0.0.1` (DNS rebinding), like the backend.
- **Untrusted text stays text.** Descriptions and other scraped strings render only as React text nodes
  (`white-space: pre-wrap`); no `dangerouslySetInnerHTML` or HTML markdown. Listing links are shown only
  for `http(s)` URLs, with `target="_blank" rel="noopener noreferrer"`.

## Alternatives considered
- **Client-only fetching with a cache library (SWR / TanStack Query).** More machinery and loading
  spinners on every page for one local user; server components give a complete first render for free.
- **Next.js server actions or a Next API proxy for writes.** Would hide the backend behind a second
  server, but adds a layer that only forwards requests; the backend already enforces origin and host.
- **Filters in React state or `localStorage`.** Lost on reload and not shareable as a link; the URL is the
  simplest store that survives both.
- **Hand-written TypeScript types.** Drift silently from the backend; generation makes drift a compile error.

## Consequences
- After any backend schema change, run `npm run gen:api` and fix what `tsc` reports.
- Every filter change is a server round trip. Fine at hundreds of jobs; revisit (client caching or
  prefetching) if the pool grows by an order of magnitude.
- The jobs list has no description or score summary (ADR 0013), so rows can't show the sketch's text
  snippet without a contract change (a `summary` field on `JobSummary`).
- Sort fields and statuses are repeated in `lib/job-query.ts` because OpenAPI exposes `sort` only as a
  string; they must be kept in step with the backend by hand.

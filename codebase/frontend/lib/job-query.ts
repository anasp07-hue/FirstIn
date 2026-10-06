import type { ApplicationStatus, DashboardFilters, Priority } from "./api/types";
import type { JobsQuery } from "./api/data";

// The backend validates these too (GET /jobs `sort` pattern); the lists are repeated here so the URL
// can be checked before a request is made.
export const PRIORITIES: Priority[] = ["high", "medium", "low"];
export const STATUSES: ApplicationStatus[] = [
  "new",
  "saved",
  "applied",
  "interviewing",
  "offer",
  "rejected",
  "archived",
];
export const SORT_FIELDS = [
  { key: "posted_at", label: "Posted" },
  { key: "score", label: "Score" },
  { key: "title", label: "Title" },
  { key: "company", label: "Company" },
  { key: "status", label: "Status" },
] as const;
export const DEFAULT_SORT = "-posted_at";
export const PAGE_SIZE = 25;

/** Everything the jobs list can be filtered or sorted by. This is what lives in the URL. */
export type JobFilters = {
  priority: Priority[];
  status: ApplicationStatus[];
  source: string[];
  remote: boolean | null;
  minScore: number | null;
  maxScore: number | null;
  q: string;
  sort: string;
  page: number;
};

export type RawParams = Record<string, string | string[] | undefined>;

function all(value: string | string[] | undefined): string[] {
  if (value === undefined) return [];
  return Array.isArray(value) ? value : [value];
}

function pick<T extends string>(values: string[], allowed: readonly T[]): T[] {
  return allowed.filter((a) => values.includes(a));
}

export function parseFilters(raw: RawParams): JobFilters {
  const minScore = Number(all(raw.min_score)[0]);
  const maxScore = Number(all(raw.max_score)[0]);
  const page = Number(all(raw.page)[0]);
  const sort = all(raw.sort)[0] ?? DEFAULT_SORT;
  const remote = all(raw.remote)[0];
  return {
    priority: pick(all(raw.priority), PRIORITIES),
    status: pick(all(raw.status), STATUSES),
    source: all(raw.source).filter((s) => s.length > 0 && s.length <= 50),
    remote: remote === "true" ? true : remote === "false" ? false : null,
    minScore: Number.isInteger(minScore) && minScore > 0 && minScore <= 100 ? minScore : null,
    maxScore:
      all(raw.max_score)[0] !== undefined && Number.isInteger(maxScore) && maxScore >= 0 && maxScore < 100
        ? maxScore
        : null,
    q: (all(raw.q)[0] ?? "").slice(0, 200),
    sort: SORT_FIELDS.some((f) => sort.replace(/^-/, "") === f.key) ? sort : DEFAULT_SORT,
    page: Number.isInteger(page) && page > 0 ? page : 1,
  };
}

/** The URL query string for these filters. `sort` is always written, which also tells the dashboard
 *  page that the URL is explicit, so its saved filters are not applied again (see dashboard page). */
export function toSearchString(f: JobFilters): string {
  const p = new URLSearchParams();
  f.priority.forEach((v) => p.append("priority", v));
  f.status.forEach((v) => p.append("status", v));
  f.source.forEach((v) => p.append("source", v));
  if (f.remote !== null) p.set("remote", String(f.remote));
  if (f.minScore !== null) p.set("min_score", String(f.minScore));
  if (f.maxScore !== null) p.set("max_score", String(f.maxScore));
  if (f.q) p.set("q", f.q);
  p.set("sort", f.sort);
  if (f.page > 1) p.set("page", String(f.page));
  return p.toString();
}

export function toApiQuery(f: JobFilters, dashboardId: number | null): JobsQuery {
  return {
    dashboard: dashboardId ?? undefined,
    priority: f.priority.length ? f.priority : undefined,
    status: f.status.length ? f.status : undefined,
    source: f.source.length ? f.source : undefined,
    remote: f.remote ?? undefined,
    min_score: f.minScore ?? undefined,
    max_score: f.maxScore ?? undefined,
    q: f.q || undefined,
    sort: f.sort,
    page: f.page,
    page_size: PAGE_SIZE,
  };
}

export const EMPTY_FILTERS: JobFilters = {
  priority: [],
  status: [],
  source: [],
  remote: null,
  minScore: null,
  maxScore: null,
  q: "",
  sort: DEFAULT_SORT,
  page: 1,
};

export function fromSaved(saved: DashboardFilters): JobFilters {
  return {
    ...EMPTY_FILTERS,
    priority: saved.priority,
    status: saved.status,
    source: saved.source,
    remote: saved.remote ?? null,
    minScore: saved.min_score ?? null,
  };
}

export function toSaved(f: JobFilters): DashboardFilters {
  return {
    priority: f.priority,
    status: f.status,
    source: f.source,
    remote: f.remote,
    min_score: f.minScore,
  };
}

export function hasSaved(saved: DashboardFilters): boolean {
  return (
    saved.priority.length > 0 ||
    saved.status.length > 0 ||
    saved.source.length > 0 ||
    (saved.remote ?? null) !== null ||
    (saved.min_score ?? null) !== null
  );
}

/** Filters that narrow the list (everything except sort, page and the search text). */
export function activeCount(f: JobFilters): number {
  return (
    (f.priority.length ? 1 : 0) +
    (f.status.length ? 1 : 0) +
    (f.source.length ? 1 : 0) +
    (f.remote !== null ? 1 : 0) +
    (f.minScore !== null || f.maxScore !== null ? 1 : 0) +
    (f.q ? 1 : 0)
  );
}

export function sameSaved(a: DashboardFilters, b: DashboardFilters): boolean {
  return JSON.stringify(normalize(a)) === JSON.stringify(normalize(b));
}

function normalize(s: DashboardFilters) {
  return {
    priority: [...s.priority].sort(),
    status: [...s.status].sort(),
    source: [...s.source].sort(),
    remote: s.remote ?? null,
    min_score: s.min_score ?? null,
  };
}

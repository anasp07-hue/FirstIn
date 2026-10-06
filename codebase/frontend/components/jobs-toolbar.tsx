"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useOptimistic, useRef, useState, useTransition } from "react";
import { ArrowDown, ArrowUp, Search } from "lucide-react";
import { api } from "@/lib/api/client";
import { detailMessage } from "@/lib/api/errors";
import type { Dashboard, Priority } from "@/lib/api/types";
import { cap } from "@/lib/format";
import {
  PRIORITIES,
  SORT_FIELDS,
  STATUSES,
  activeCount,
  parseFilters,
  sameSaved,
  toSaved,
  toSearchString,
  EMPTY_FILTERS,
  type JobFilters,
  type RawParams,
} from "@/lib/job-query";
import { MultiSelect } from "./multi-select";
import { useApp } from "./providers";

/**
 * All the controls above the list. The URL is the single source of truth: every control reads its
 * value from the query string and changes it with router.replace, so a view can be bookmarked,
 * shared and restored with the back button. Any change returns to page 1.
 */
export function JobsToolbar({
  sources,
  dashboard,
}: {
  sources: string[];
  dashboard: Dashboard | null;
}) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [pending, start] = useTransition();

  const urlFilters = useMemo(() => {
    const raw: RawParams = {};
    for (const key of new Set(params.keys())) raw[key] = params.getAll(key);
    return parseFilters(raw);
  }, [params]);
  // While a change is on its way to the URL, the controls show it already, and the next change builds
  // on it. Reading the URL alone would let two quick clicks overwrite each other.
  const [filters, setOptimistic] = useOptimistic(urlFilters);

  function update(patch: Partial<JobFilters>) {
    const next = { ...filters, page: 1, ...patch };
    start(() => {
      setOptimistic(next);
      router.replace(`${pathname}?${toSearchString(next)}`, { scroll: false });
    });
  }

  const sort = filters.sort.replace(/^-/, "");
  const descending = filters.sort.startsWith("-");
  function sortBy(key: string) {
    // A second click on the active column reverses it. A new column starts the natural way:
    // newest and highest first, text A to Z.
    if (sort === key) return update({ sort: descending ? key : `-${key}` });
    update({ sort: key === "posted_at" || key === "score" ? `-${key}` : key });
  }

  return (
    <div className="space-y-2 px-4 pb-2" aria-busy={pending}>
      <div className="flex flex-wrap items-center gap-2">
        <SearchBox value={filters.q} onCommit={(q) => update({ q })} />

        <fieldset className="flex items-center gap-1">
          <legend className="sr-only">Priority</legend>
          {PRIORITIES.map((p) => (
            <PriorityToggle
              key={p}
              priority={p}
              on={filters.priority.includes(p)}
              onToggle={() =>
                update({
                  priority: filters.priority.includes(p)
                    ? filters.priority.filter((x) => x !== p)
                    : [...filters.priority, p],
                })
              }
            />
          ))}
        </fieldset>

        <MultiSelect
          label="Status"
          options={STATUSES.map((s) => ({ value: s, label: cap(s) }))}
          selected={filters.status}
          onChange={(v) => update({ status: STATUSES.filter((s) => v.includes(s)) })}
        />
        <MultiSelect
          label="Source"
          options={sources.map((s) => ({ value: s, label: s }))}
          selected={filters.source}
          onChange={(source) => update({ source })}
        />
        <label className="flex items-center gap-1.5">
          <span className="sr-only">Remote</span>
          <select
            className="field"
            value={filters.remote === null ? "" : String(filters.remote)}
            onChange={(e) => update({ remote: e.target.value === "" ? null : e.target.value === "true" })}
          >
            <option value="">Any location</option>
            <option value="true">Remote</option>
            <option value="false">Not remote</option>
          </select>
        </label>
        <div className="flex items-center gap-1 text-muted">
          <span id="score-range">Score</span>
          <ScoreInput
            label="Minimum score"
            value={filters.minScore}
            onCommit={(minScore) => update(scoreRange(minScore, filters.maxScore))}
          />
          <span aria-hidden>–</span>
          <ScoreInput
            label="Maximum score"
            value={filters.maxScore}
            onCommit={(maxScore) => update(scoreRange(filters.minScore, maxScore))}
          />
        </div>

        {activeCount(filters) > 0 && (
          <button
            type="button"
            className="btn btn-quiet"
            onClick={() => update({ ...EMPTY_FILTERS, sort: filters.sort })}
          >
            Clear filters
          </button>
        )}
        {dashboard && <SaveView dashboard={dashboard} filters={filters} />}
      </div>

      <div className="flex flex-wrap items-center gap-1 text-[13px]" role="group" aria-label="Sort by">
        <span className="mr-1 text-muted">Sort</span>
        {SORT_FIELDS.map((f) => {
          const on = sort === f.key;
          const Arrow = descending ? ArrowDown : ArrowUp;
          return (
            <button
              key={f.key}
              type="button"
              onClick={() => sortBy(f.key)}
              aria-pressed={on}
              aria-label={
                on ? `Sort by ${f.label}, ${descending ? "descending" : "ascending"}` : `Sort by ${f.label}`
              }
              className={`inline-flex h-7 items-center gap-1 rounded-sm border px-2 ${
                on ? "border-line-strong bg-sunken font-medium" : "border-transparent text-muted hover:bg-sunken"
              }`}
            >
              {f.label}
              {on && <Arrow size={12} aria-hidden />}
            </button>
          );
        })}
      </div>
    </div>
  );
}

function PriorityToggle({
  priority,
  on,
  onToggle,
}: {
  priority: Priority;
  on: boolean;
  onToggle: () => void;
}) {
  const tone = {
    high: "border-high bg-high-soft text-high",
    medium: "border-medium bg-medium-soft text-medium",
    low: "border-low bg-low-soft text-low",
  }[priority];
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onToggle}
      className={`h-8 rounded-sm border px-2.5 font-medium ${on ? tone : "border-line-strong bg-surface text-muted hover:bg-sunken"}`}
    >
      {cap(priority)}
    </button>
  );
}

function SearchBox({ value, onCommit }: { value: string; onCommit: (q: string) => void }) {
  const [draft, setDraft] = useState(value);
  const [seenUrl, setSeenUrl] = useState(value);
  const [sent, setSent] = useState(value);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // The timer calls the newest onCommit, so it builds on the filters as they are when it fires.
  const commit = useRef(onCommit);
  useEffect(() => {
    commit.current = onCommit;
  });
  // Leaving the page (e.g. opening a job) cancels a search that hasn't been sent yet.
  useEffect(() => () => {
    if (timer.current) clearTimeout(timer.current);
  }, []);

  // The URL changed from outside (Clear filters, back button): show it, unless it is our own echo.
  if (value !== seenUrl) {
    setSeenUrl(value);
    if (value !== sent) {
      setDraft(value);
      setSent(value);
    }
  }

  function change(next: string) {
    setDraft(next);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      setSent(next.trim());
      commit.current(next.trim());
    }, 300);
  }

  return (
    <div className="relative w-full sm:w-64">
      <Search size={14} aria-hidden className="pointer-events-none absolute top-2.5 left-2.5 text-muted" />
      <input
        type="search"
        aria-label="Search title, company, location or description"
        placeholder="Search jobs"
        className="field w-full pl-8"
        value={draft}
        maxLength={200}
        onChange={(e) => change(e.target.value)}
      />
    </div>
  );
}

/** A minimum above the maximum is read as the range the other way round. */
function scoreRange(min: number | null, max: number | null): Pick<JobFilters, "minScore" | "maxScore"> {
  return min !== null && max !== null && min > max
    ? { minScore: max, maxScore: min }
    : { minScore: min, maxScore: max };
}

function ScoreInput({
  label,
  value,
  onCommit,
}: {
  label: string;
  value: number | null;
  onCommit: (n: number | null) => void;
}) {
  const isMin = label.startsWith("Min");
  const commit = (el: HTMLInputElement) => {
    let n = el.value === "" ? null : Math.min(100, Math.max(0, Math.round(Number(el.value))));
    // 0 as a minimum or 100 as a maximum is no limit at all.
    if (n === null || Number.isNaN(n) || (isMin ? n === 0 : n === 100)) n = null;
    if (n !== value) onCommit(n);
    else el.value = value === null ? "" : String(value); // show what is applied, not what was typed
  };
  return (
    <input
      key={value ?? "none"}
      type="number"
      inputMode="numeric"
      min={0}
      max={100}
      aria-label={label}
      placeholder={isMin ? "0" : "100"}
      defaultValue={value ?? ""}
      className="field w-16 text-right"
      onBlur={(e) => commit(e.currentTarget)}
      onKeyDown={(e) => e.key === "Enter" && commit(e.currentTarget)}
    />
  );
}

/** Stores the current priority/status/source/remote/min-score as the dashboard's default view. */
function SaveView({ dashboard, filters }: { dashboard: Dashboard; filters: JobFilters }) {
  const router = useRouter();
  const { toast } = useApp();
  const [busy, setBusy] = useState(false);
  const current = toSaved(filters);
  if (sameSaved(current, dashboard.filters)) return null;

  async function save() {
    setBusy(true);
    try {
      const { data, error } = await api.PATCH("/dashboards/{dashboard_id}", {
        params: { path: { dashboard_id: dashboard.id } },
        body: { filters: current },
      });
      if (data) {
        toast({ kind: "success", title: "Saved as this dashboard's default view" });
        router.refresh();
      } else {
        toast({ kind: "error", title: "View not saved", detail: [detailMessage(error)] });
      }
    } catch {
      toast({ kind: "error", title: "View not saved", detail: ["Could not reach the backend."] });
    } finally {
      setBusy(false);
    }
  }

  return (
    <button type="button" className="btn" onClick={save} disabled={busy}>
      Save as default view
    </button>
  );
}

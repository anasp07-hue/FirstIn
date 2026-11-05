import { Suspense } from "react";
import { getDashboards, getJobs, getStats } from "@/lib/api/data";
import type { Dashboard } from "@/lib/api/types";
import {
  EMPTY_FILTERS,
  PAGE_SIZE,
  activeCount,
  toApiQuery,
  toSearchString,
  type JobFilters,
} from "@/lib/job-query";
import { AddJobButton } from "./add-job";
import { DashboardActions, MarkViewed, RefreshButton } from "./dashboard-actions";
import { JobRow } from "./job-row";
import { JobsToolbar } from "./jobs-toolbar";
import { KeyNav } from "./key-nav";
import { Pagination } from "./pagination";
import { ApiErrorPanel, ClearFiltersLink, EmptyState, JobRowsSkeleton } from "./states";
import { TimeLabel } from "./time-label";
import Link from "next/link";
import { redirect } from "next/navigation";

/** The jobs list for All jobs (`dashboard` null) or one dashboard. */
export async function JobsView({
  basePath,
  dashboard,
  filters,
}: {
  basePath: string;
  dashboard: Dashboard | null;
  filters: JobFilters;
}) {
  const [stats, dashboards] = await Promise.all([getStats(), getDashboards()]);
  const choices = dashboards.ok ? dashboards.data.map((d) => ({ id: d.id, name: d.name })) : [];
  const sources = Array.from(
    new Set([...(stats.ok ? stats.data.sources.map((s) => s.source) : []), ...filters.source]),
  ).sort();
  const queryString = toSearchString(filters);

  return (
    <div>
      {dashboard && <MarkViewed id={dashboard.id} hadNew={dashboard.new_jobs > 0} />}
      <header className="flex flex-wrap items-start justify-between gap-3 px-4 pt-5 pb-3">
        <div className="min-w-0">
          <h1 className="truncate text-xl font-semibold">{dashboard ? dashboard.name : "All jobs"}</h1>
          <p className="mt-0.5 text-muted">
            {dashboard ? (
              <>
                {dashboard.keywords.join(", ")}
                <span aria-hidden> · </span>
                {dashboard.include_similar ? "similar listings included" : "exact keywords only"}
                <span aria-hidden> · </span>
                {dashboard.last_refreshed_at ? (
                  <TimeLabel iso={dashboard.last_refreshed_at} prefix="refreshed " />
                ) : (
                  "never refreshed"
                )}
              </>
            ) : (
              "Every job in the database, once, across all dashboards"
            )}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <AddJobButton dashboards={choices} dashboardId={dashboard?.id ?? null} />
          {dashboard && <DashboardActions dashboard={dashboard} />}
        </div>
      </header>

      <div className="border-b border-line pt-1 md:sticky md:top-0 md:z-10 md:bg-bg">
        <JobsToolbar sources={sources} dashboard={dashboard} />
      </div>

      <Suspense key={`${basePath}?${queryString}`} fallback={<JobRowsSkeleton />}>
        <JobsResults basePath={basePath} dashboard={dashboard} filters={filters} />
      </Suspense>
    </div>
  );
}

async function JobsResults({
  basePath,
  dashboard,
  filters,
}: {
  basePath: string;
  dashboard: Dashboard | null;
  filters: JobFilters;
}) {
  const result = await getJobs(toApiQuery(filters, dashboard?.id ?? null));
  if (!result.ok) {
    return (
      <div className="p-4">
        <ApiErrorPanel error={result.error} what="The jobs list" />
      </div>
    );
  }
  const { items, total, pages } = result.data;
  const clearHref = `${basePath}?${toSearchString({ ...EMPTY_FILTERS, sort: filters.sort })}`;

  if (filters.page > pages && total > 0) {
    redirect(`${basePath}?${toSearchString({ ...filters, page: pages })}`);
  }

  if (items.length === 0) {
    if (activeCount(filters) > 0) {
      return (
        <EmptyState
          title="No jobs match these filters"
          action={<ClearFiltersLink href={clearHref} />}
        >
          Widen the priority, status or score range, or clear the search text.
        </EmptyState>
      );
    }
    if (dashboard) {
      return (
        <EmptyState
          title="No jobs in this dashboard yet"
          action={<RefreshButton dashboard={dashboard} primary />}
        >
          Refresh searches every configured source for {dashboard.keywords.join(", ")}. It can take
          a minute.
        </EmptyState>
      );
    }
    return (
      <EmptyState
        title="No jobs yet"
        action={
          <Link href="/stats" className="btn">
            See source status
          </Link>
        }
      >
        Create a dashboard from the sidebar, then refresh it to fetch listings.
      </EmptyState>
    );
  }

  const backTo = `${basePath}?${toSearchString(filters)}`;
  return (
    <section aria-label="Jobs">
      <p className="px-4 py-2 text-muted" aria-live="polite">
        {total} {total === 1 ? "job" : "jobs"}
        {filters.page > 1 && ` · showing ${(filters.page - 1) * PAGE_SIZE + 1}–${(filters.page - 1) * PAGE_SIZE + items.length}`}
      </p>
      <KeyNav>
        {items.map((job) => (
          <JobRow key={job.id} job={job} backTo={backTo} />
        ))}
      </KeyNav>
      <Pagination basePath={basePath} filters={filters} pages={pages} total={total} />
    </section>
  );
}

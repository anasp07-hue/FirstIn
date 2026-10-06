import { notFound, redirect } from "next/navigation";
import { ApiErrorPanel } from "@/components/states";
import { JobsView } from "@/components/jobs-view";
import { getDashboards } from "@/lib/api/data";
import { fromSaved, hasSaved, parseFilters, toSearchString } from "@/lib/job-query";

export async function generateMetadata({ params }: PageProps<"/d/[id]">) {
  const { id } = await params;
  const dashboards = await getDashboards();
  const name = dashboards.ok ? dashboards.data.find((d) => String(d.id) === id)?.name : null;
  return { title: name ?? "Dashboard" };
}

export default async function DashboardPage({ params, searchParams }: PageProps<"/d/[id]">) {
  const { id } = await params;
  const raw = await searchParams;
  const dashboards = await getDashboards();
  if (!dashboards.ok) {
    return (
      <div className="p-4 pt-6">
        <ApiErrorPanel error={dashboards.error} what="The dashboard" />
      </div>
    );
  }
  const dashboard = dashboards.data.find((d) => String(d.id) === id);
  if (!dashboard) notFound();

  // Saved-filters rule: a dashboard opened with an empty query string gets its saved view
  // (priority, status, source, remote, min score) written into the URL. The client always writes
  // `sort` when it changes anything, so "Clear filters" is a non-empty URL and is not undone here.
  if (Object.keys(raw).length === 0 && hasSaved(dashboard.filters)) {
    redirect(`/d/${dashboard.id}?${toSearchString(fromSaved(dashboard.filters))}`);
  }

  return <JobsView basePath={`/d/${dashboard.id}`} dashboard={dashboard} filters={parseFilters(raw)} />;
}

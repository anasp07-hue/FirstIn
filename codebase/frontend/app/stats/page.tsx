import { BarList, PerDayChart } from "@/components/charts";
import { SourceHealth } from "@/components/source-health";
import { ApiErrorPanel } from "@/components/states";
import { getStats } from "@/lib/api/data";
import { cap } from "@/lib/format";
import { sourceLabel } from "@/lib/sources";
import { PRIORITIES, STATUSES } from "@/lib/job-query";

export const metadata = { title: "Stats" };

export default async function StatsPage() {
  const result = await getStats();
  if (!result.ok) {
    return (
      <div className="p-4 pt-6">
        <ApiErrorPanel error={result.error} what="The stats" />
      </div>
    );
  }
  const s = result.data;

  const perSource = new Map<string, number>();
  for (const d of s.found_per_day) perSource.set(d.source, (perSource.get(d.source) ?? 0) + d.jobs);
  const failing = s.sources.reduce((n, x) => n + x.failed, 0);

  return (
    <div className="px-4 pt-5 pb-12">
      <h1 className="text-xl font-semibold">Stats</h1>

      <dl className="mt-4 grid grid-cols-2 gap-x-8 gap-y-4 border-y border-line py-4 sm:grid-cols-4 lg:max-w-3xl">
        <Figure label="Open jobs" value={s.open_jobs} />
        <Figure label="All jobs ever seen" value={s.total_jobs} />
        <Figure label="Average score" value={s.average_score ?? "–"} />
        <Figure label="Boards failing" value={failing} />
      </dl>

      <div className="mt-8 grid gap-10 lg:grid-cols-2 lg:max-w-5xl">
        <section aria-labelledby="day-h" className="lg:col-span-2">
          <h2 id="day-h" className="mb-3 font-semibold">
            New listings per day, last 30 days
          </h2>
          <PerDayChart found={s.found_per_day} />
        </section>

        <section aria-labelledby="src-h">
          <h2 id="src-h" className="mb-3 font-semibold">
            New listings by source, last 30 days
          </h2>
          <BarList
            empty="Nothing found yet. Refresh a dashboard."
            rows={[...perSource]
              .sort((a, b) => b[1] - a[1])
              .map(([source, value]) => ({ label: sourceLabel(source), value }))}
          />
        </section>

        <section aria-labelledby="status-h">
          <h2 id="status-h" className="mb-3 font-semibold">
            Applications by status
          </h2>
          <BarList
            empty="No jobs yet."
            rows={STATUSES.map((st) => ({ label: cap(st), value: s.by_status[st] ?? 0 }))}
          />
        </section>

        <section aria-labelledby="prio-h">
          <h2 id="prio-h" className="mb-3 font-semibold">
            Scored jobs by priority
          </h2>
          <BarList
            empty="Nothing scored yet."
            rows={PRIORITIES.map((p) => ({ label: cap(p), value: s.by_priority[p] ?? 0 }))}
          />
        </section>
      </div>

      <section aria-labelledby="health-h" className="mt-10 max-w-5xl">
        <h2 id="health-h" className="mb-2 font-semibold">
          Source health
        </h2>
        <SourceHealth sources={s.sources} problems={s.problems} />
      </section>
    </div>
  );
}

function Figure({ label, value }: { label: string; value: number | string }) {
  return (
    <div>
      <dt className="text-xs text-muted">{label}</dt>
      <dd className="text-2xl font-semibold">{value}</dd>
    </div>
  );
}

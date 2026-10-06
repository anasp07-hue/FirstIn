import { CheckCircle2, XCircle } from "lucide-react";
import { BarList, PerDayChart } from "@/components/charts";
import { ApiErrorPanel } from "@/components/states";
import { TimeLabel } from "@/components/time-label";
import { getStats } from "@/lib/api/data";
import { cap } from "@/lib/format";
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
  const failing = s.sources.filter((x) => !x.healthy).length;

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
            rows={[...perSource].sort((a, b) => b[1] - a[1]).map(([label, value]) => ({ label, value }))}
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
        {s.sources.length === 0 ? (
          <p className="text-muted">No source has run yet. Refresh a dashboard to fetch listings.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-[13px]">
              <thead className="border-b border-line-strong text-muted">
                <tr>
                  <th className="py-1.5 pr-4 font-medium">Source</th>
                  <th className="py-1.5 pr-4 font-medium">Board</th>
                  <th className="py-1.5 pr-4 font-medium">Last run</th>
                  <th className="py-1.5 pr-4 font-medium">Result</th>
                </tr>
              </thead>
              <tbody>
                {s.sources.map((x) => (
                  <tr key={`${x.source}/${x.board}`} className="h-9 border-b border-line align-top">
                    <td className="py-2 pr-4">{x.source}</td>
                    <td className="py-2 pr-4">{x.board}</td>
                    <td className="py-2 pr-4 whitespace-nowrap text-muted">
                      <TimeLabel iso={x.last_run_at} />
                    </td>
                    <td className="py-2 pr-4">
                      {x.healthy ? (
                        <span className="inline-flex items-center gap-1 text-high">
                          <CheckCircle2 size={14} aria-hidden /> Healthy
                        </span>
                      ) : (
                        <span className="text-danger">
                          <span className="inline-flex items-center gap-1 font-medium">
                            <XCircle size={14} aria-hidden /> Failing
                          </span>
                          <span className="block max-w-md break-words text-muted">{x.last_error}</span>
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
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

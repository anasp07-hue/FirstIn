import { TimeLabel } from "./time-label";
import type { Stats } from "@/lib/api/types";
import { sourceLabel } from "@/lib/sources";

type Summary = Stats["sources"][number];
type Problem = Stats["problems"][number];

const STATE_LABEL: Record<Problem["state"], string> = {
  failed: "Failed",
  not_run: "Not run",
  incomplete: "Stopped early",
  ok: "OK",
};
// Worst first: the order of the "Boards to look at" groups, their rows and their summaries.
const SEVERITY: Problem["state"][] = ["failed", "incomplete", "not_run", "ok"];
const rank = (state: Problem["state"]) => SEVERITY.indexOf(state);

const STATE_TONE: Record<Problem["state"], string> = {
  failed: "text-danger",
  not_run: "text-muted",
  incomplete: "text-medium",
  ok: "text-high",
};

/**
 * Each source's boards by the state of their last run (one row per source: there are thousands
 * of company boards), then only the boards that need a look, grouped by source. "Not run" is on
 * purpose (no key, no budget, turned off), so it isn't shown as a failure.
 */
export function SourceHealth({ sources, problems }: { sources: Summary[]; problems: Problem[] }) {
  if (sources.length === 0) {
    return <p className="text-muted">No source has run yet. Refresh a dashboard to fetch listings.</p>;
  }
  const bySource = new Map<string, Problem[]>();
  for (const p of problems) bySource.set(p.source, [...(bySource.get(p.source) ?? []), p]);
  const groups = [...bySource]
    .map(([source, rows]) => [source, rows.toSorted((a, b) => rank(a.state) - rank(b.state))] as const)
    .toSorted(([, a], [, b]) => {
      const worst = rank(a[0].state) - rank(b[0].state);
      return worst !== 0 ? worst : b.length - a.length;
    });

  return (
    <>
      <div className="overflow-x-auto lg:max-w-3xl">
        <table className="w-full text-left text-[13px] tabular-nums">
          <thead className="border-b border-line-strong text-muted">
            <tr className="whitespace-nowrap">
              <th scope="col" className="py-1.5 pr-4 font-medium">
                Source
              </th>
              <th scope="col" className="hidden py-1.5 pr-4 text-right font-medium sm:table-cell">
                Boards
              </th>
              <th scope="col" className="py-1.5 pr-4 text-right font-medium">
                OK
              </th>
              <th scope="col" className="py-1.5 pr-4 text-right font-medium">
                Failed
              </th>
              <th scope="col" className="py-1.5 pr-4 text-right font-medium">
                Not run
              </th>
              <th scope="col" className="py-1.5 pr-4 text-right font-medium">
                Stopped early
              </th>
              <th scope="col" className="py-1.5 pl-4 font-medium">
                Last run
              </th>
            </tr>
          </thead>
          <tbody>
            {sources.map((x) => (
              <tr key={x.source} className="h-9 border-b border-line">
                <td className="py-2 pr-4 font-medium whitespace-nowrap">{sourceLabel(x.source)}</td>
                <Count value={x.boards} className="hidden sm:table-cell" />
                <Count value={x.ok} />
                <Count value={x.failed} tone="text-danger font-medium" />
                <Count value={x.not_run} />
                <Count value={x.incomplete} tone="text-medium" />
                <td className="py-2 pl-4 whitespace-nowrap text-muted">
                  <TimeLabel iso={x.last_run_at} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h3 className="mt-6 mb-2 text-[13px] font-semibold">Boards to look at</h3>
      {problems.length === 0 ? (
        <p className="text-[13px] text-muted">Every board&apos;s last run worked.</p>
      ) : (
        <div className="divide-y divide-line border-y border-line lg:max-w-3xl">
          {groups.map(([source, rows]) => (
            <details key={source} open={rows.some((r) => r.state === "failed") && rows.length <= 10}>
              <summary className="cursor-pointer py-2 text-[13px]">
                <span className="font-medium">{sourceLabel(source)}</span>
                <span className="text-muted"> · {describe(rows)}</span>
              </summary>
              <ul className="pb-2 pl-4 text-[13px]">
                {rows.map((r) => (
                  <li
                    key={r.board}
                    className="grid gap-x-4 py-1 sm:grid-cols-[minmax(8rem,14rem)_6.5rem_1fr_auto]"
                  >
                    <span className="truncate" title={r.board}>
                      {r.board}
                    </span>
                    <span className={STATE_TONE[r.state]}>{STATE_LABEL[r.state]}</span>
                    <span className="break-words text-muted">{r.reason ?? ""}</span>
                    <span className="whitespace-nowrap text-muted">
                      <TimeLabel iso={r.last_run_at} />
                    </span>
                  </li>
                ))}
              </ul>
            </details>
          ))}
        </div>
      )}
    </>
  );
}

function Count({
  value,
  tone = "",
  className = "",
}: {
  value: number;
  tone?: string;
  className?: string;
}) {
  return (
    <td className={`py-2 pr-4 text-right ${value === 0 ? "text-muted" : tone} ${className}`}>
      {value}
    </td>
  );
}

/** "3 failed, 1 not run" */
function describe(rows: Problem[]): string {
  const counts = new Map<Problem["state"], number>();
  for (const r of rows) counts.set(r.state, (counts.get(r.state) ?? 0) + 1);
  return [...counts]
    .toSorted(([a], [b]) => rank(a) - rank(b))
    .map(([state, n]) => `${n} ${STATE_LABEL[state].toLowerCase()}`)
    .join(", ");
}

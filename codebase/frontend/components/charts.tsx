import type { Stats } from "@/lib/api/types";

/** Horizontal bars: one hue (magnitude only), the value written at the end, so no legend is needed. */
export function BarList({
  rows,
  empty,
}: {
  rows: { label: string; value: number }[];
  empty: string;
}) {
  const max = Math.max(1, ...rows.map((r) => r.value));
  if (rows.every((r) => r.value === 0)) return <p className="text-muted">{empty}</p>;
  return (
    <ul className="space-y-1.5">
      {rows.map((r) => (
        <li key={r.label} className="grid grid-cols-[96px_minmax(0,1fr)_40px] items-center gap-2 text-[13px]">
          <span className="truncate" title={r.label}>
            {r.label}
          </span>
          <span className="h-3 bg-sunken" aria-hidden>
            <span
              className="block h-full rounded-r-sm bg-[var(--bar)]"
              style={{ width: `${(r.value / max) * 100}%` }}
            />
          </span>
          <span className="text-right font-medium">{r.value}</span>
        </li>
      ))}
    </ul>
  );
}

/** The last `days` UTC days, oldest first, zero-filled so gaps are visible as gaps. */
function dayTotals(found: Stats["found_per_day"], days: number) {
  const byDay = new Map<string, number>();
  for (const f of found) byDay.set(f.day, (byDay.get(f.day) ?? 0) + f.jobs);
  const out: { day: string; jobs: number }[] = [];
  const today = new Date();
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate() - i));
    const day = d.toISOString().slice(0, 10);
    out.push({ day, jobs: byDay.get(day) ?? 0 });
  }
  return out;
}

export function PerDayChart({ found, days = 30 }: { found: Stats["found_per_day"]; days?: number }) {
  const data = dayTotals(found, days);
  const max = Math.max(1, ...data.map((d) => d.jobs));
  const total = data.reduce((n, d) => n + d.jobs, 0);
  if (total === 0) return <p className="text-muted">No new listings in the last {days} days.</p>;
  const W = 600;
  const H = 120;
  const step = W / data.length;
  return (
    <div>
      <svg
        viewBox={`0 0 ${W} ${H + 18}`}
        role="img"
        aria-label={`New listings per day over the last ${days} days, ${total} in total, peak ${max} in one day`}
        className="w-full max-w-2xl"
      >
        <line x1="0" x2={W} y1={H} y2={H} stroke="var(--border-strong)" />
        <line x1="0" x2={W} y1={0.5} y2={0.5} stroke="var(--border)" strokeDasharray="2 3" />
        <text x="0" y="10" fontSize="10" fill="var(--muted)" dy="-1">
          {max}
        </text>
        {data.map((d, i) => {
          const h = (d.jobs / max) * (H - 14);
          return (
            <g key={d.day}>
              <rect x={i * step} y={0} width={step} height={H} fill="transparent">
                <title>{`${d.day}: ${d.jobs} new`}</title>
              </rect>
              {d.jobs > 0 && (
                <rect
                  x={i * step + 2}
                  y={H - h}
                  width={Math.max(2, step - 4)}
                  height={h}
                  rx="2"
                  fill="var(--bar)"
                  pointerEvents="none"
                />
              )}
            </g>
          );
        })}
        <text x="0" y={H + 13} fontSize="10" fill="var(--muted)">
          {data[0].day}
        </text>
        <text x={W} y={H + 13} fontSize="10" fill="var(--muted)" textAnchor="end">
          {data[data.length - 1].day}
        </text>
      </svg>
      <details className="mt-2 text-[13px]">
        <summary className="cursor-pointer text-muted">Show as table</summary>
        <table className="mt-2 w-48">
          <thead>
            <tr className="text-left text-muted">
              <th className="font-medium">Day (UTC)</th>
              <th className="text-right font-medium">New</th>
            </tr>
          </thead>
          <tbody>
            {data
              .filter((d) => d.jobs > 0)
              .reverse()
              .map((d) => (
                <tr key={d.day}>
                  <td>{d.day}</td>
                  <td className="text-right">{d.jobs}</td>
                </tr>
              ))}
          </tbody>
        </table>
      </details>
    </div>
  );
}

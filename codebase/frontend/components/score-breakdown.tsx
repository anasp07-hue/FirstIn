import type { Check, JobDetail } from "@/lib/api/types";
import { cap } from "@/lib/format";
import { PriorityBadge, ScoreBadge } from "./badges";
import { TimeLabel } from "./time-label";

const COMPONENTS = [
  { key: "semantic", label: "Semantic similarity" },
  { key: "keyword", label: "Keyword coverage" },
  { key: "requirements", label: "Requirements fit" },
] as const;

const CHECK_TEXT: Record<Check["status"], string> = {
  pass: "Meets",
  partial: "Partly",
  fail: "Doesn't meet",
  unknown: "Unknown",
  "n/a": "Not asked",
};
const CHECK_TONE: Record<Check["status"], string> = {
  pass: "text-high",
  partial: "text-medium",
  fail: "text-danger",
  unknown: "text-muted",
  "n/a": "text-muted",
};

export function ScoreBreakdown({ score }: { score: NonNullable<JobDetail["score"]> }) {
  const ex = score.explanation;
  return (
    <section aria-labelledby="score-h" className="space-y-4">
      <div className="flex items-center gap-3">
        <ScoreBadge score={score.total} priority={score.priority} size={56} />
        <div>
          <h2 id="score-h" className="font-semibold">
            Match score <PriorityBadge priority={score.priority} />
          </h2>
          <p className="text-xs text-muted">
            <TimeLabel iso={score.scored_at} prefix="scored " />
          </p>
        </div>
      </div>

      {ex.caps.length > 0 && (
        <p className="max-w-prose border-l-2 border-medium pl-2 text-[13px]">
          <span className="font-medium">Capped at {score.total}</span>
          {ex.uncapped_total != null && <span className="text-muted"> (was {ex.uncapped_total})</span>}
          : {ex.caps.join("; ")}.
        </p>
      )}

      {ex.summary && <p className="max-w-prose text-muted">{ex.summary}</p>}

      <dl className="space-y-2">
        {COMPONENTS.map(({ key, label }) => {
          const value = score[key];
          const weight = ex.weights_used[key];
          return (
            <div key={key}>
              <dt className="flex justify-between text-[13px]">
                <span>
                  {label}
                  {weight !== undefined && (
                    <span className="text-muted"> · weight {Math.round(weight * 100)}%</span>
                  )}
                </span>
                <span className="font-medium">{value === null ? "n/a" : Math.round(value * 100)}</span>
              </dt>
              <dd className="mt-1 h-1.5 bg-sunken" aria-hidden>
                <div className="h-full bg-[var(--bar)]" style={{ width: `${Math.round((value ?? 0) * 100)}%` }} />
              </dd>
            </div>
          );
        })}
      </dl>

      <SkillList title="Required skills you have" items={ex.matched_required} tone="text-high" />
      <SkillList title="Required skills missing" items={ex.missing_required} tone="text-danger" gap />
      <SkillList title="Nice-to-have you have" items={ex.matched_nice} tone="text-high" />
      <SkillList title="Nice-to-have missing" items={ex.missing_nice} tone="text-muted" gap />

      {ex.checks.length > 0 && (
        <div>
          <h3 className="mb-1 text-[13px] font-medium">Requirements</h3>
          <ul className="divide-y divide-line border-y border-line">
            {ex.checks.map((c) => (
              <li key={c.name} className="grid grid-cols-[110px_1fr] gap-2 py-1.5 text-[13px]">
                <span>
                  {cap(c.name)}
                  <span className={`block text-xs font-medium ${CHECK_TONE[c.status]}`}>
                    {CHECK_TEXT[c.status]}
                  </span>
                </span>
                <span className="text-muted">{c.detail}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

function SkillList({
  title,
  items,
  tone,
  gap = false,
}: {
  title: string;
  items: string[];
  tone: string;
  gap?: boolean;
}) {
  if (items.length === 0) return null;
  return (
    <div>
      <h3 className="mb-1 text-[13px] font-medium">
        {title} <span className="font-normal text-muted">({items.length})</span>
      </h3>
      <ul className="flex flex-wrap gap-1">
        {items.map((s) => (
          <li
            key={s}
            className={`rounded-sm border border-line-strong px-1.5 text-[13px] ${tone} ${gap ? "border-dashed" : ""}`}
          >
            {s}
          </li>
        ))}
      </ul>
    </div>
  );
}

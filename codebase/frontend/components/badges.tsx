import type { Priority } from "@/lib/api/types";
import { cap } from "@/lib/format";

const TONE: Record<Priority, string> = {
  high: "bg-high-soft text-high border-high/40",
  medium: "bg-medium-soft text-medium border-medium/40",
  low: "bg-low-soft text-low border-low/40",
};

/** Priority is always text as well as colour. */
export function PriorityBadge({ priority }: { priority: Priority | null }) {
  if (!priority) return <span className="text-xs text-muted">Not scored</span>;
  return (
    <span
      className={`inline-flex h-5 items-center rounded-sm border px-1.5 text-xs font-medium ${TONE[priority]}`}
    >
      {cap(priority)}
    </span>
  );
}

/** A circle, as in the sketch: the number carries the information, the tint repeats the priority. */
export function ScoreBadge({
  score,
  priority,
  size = 40,
}: {
  score: number | null;
  priority: Priority | null;
  size?: number;
}) {
  const tone = priority ? TONE[priority] : "bg-sunken text-muted border-line-strong";
  return (
    <span
      className={`inline-flex items-center justify-center rounded-full border font-semibold tabular-nums ${tone}`}
      style={{ width: size, height: size, fontSize: size >= 48 ? 18 : 14 }}
      title={score === null ? "Not scored yet" : `Match score ${score} of 100`}
      aria-label={score === null ? "Not scored yet" : `Match score ${score} of 100`}
    >
      {score ?? "–"}
    </span>
  );
}

import { exactTime, relativeTime } from "@/lib/format";

/** Relative text, exact date on hover. */
export function TimeLabel({ iso, prefix = "" }: { iso: string; prefix?: string }) {
  return (
    <time dateTime={iso} title={exactTime(iso)}>
      {prefix}
      {relativeTime(iso)}
    </time>
  );
}

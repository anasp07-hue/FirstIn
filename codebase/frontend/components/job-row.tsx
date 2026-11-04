import Link from "next/link";
import type { JobSummary } from "@/lib/api/types";
import { employmentLabel } from "@/lib/format";
import { AdzunaCredit, hasAdzuna } from "./adzuna-credit";
import { PriorityBadge, ScoreBadge } from "./badges";
import { OpenListing } from "./open-listing";
import { StatusSelect } from "./status-select";
import { TimeLabel } from "./time-label";

/**
 * One job. The list endpoint leaves out the description (it can be large), so the third line shows
 * what the list does carry: sources and when we first saw it. The full text is on the detail page.
 */
export function JobRow({ job, backTo }: { job: JobSummary; backTo: string }) {
  const label = `${job.title} at ${job.company}`;
  const facts = [
    job.remote === true ? "Remote" : job.remote === false ? "On-site" : null,
    employmentLabel(job.employment_type),
    job.location,
  ].filter((f): f is string => Boolean(f));

  return (
    <li className="grid grid-cols-[56px_minmax(0,1fr)] gap-x-4 gap-y-2 border-b border-line px-4 py-3 hover:bg-surface sm:grid-cols-[56px_minmax(0,1fr)_auto]">
      <div className="flex flex-col items-center gap-1 text-xs text-muted">
        <ScoreBadge score={job.score} priority={job.priority} />
        {job.posted_at ? (
          <TimeLabel iso={job.posted_at} />
        ) : (
          <span title="The listing has no posted date">no date</span>
        )}
      </div>

      <div className="min-w-0">
        <h3 className="truncate text-[15px] font-semibold" title={label}>
          <Link
            href={`/jobs/${job.id}?back=${encodeURIComponent(backTo)}`}
            data-row-link
            className="hover:underline"
          >
            {job.title}
          </Link>
          <span className="font-normal text-muted"> – {job.company}</span>
        </h3>
        {facts.length > 0 && (
          <p className="mt-0.5 flex min-w-0 items-center text-muted">
            {facts.map((f, i) => (
              <span
                key={i}
                className={`flex items-center ${i === facts.length - 1 ? "min-w-0" : "shrink-0"}`}
              >
                {i > 0 && <span aria-hidden className="mx-2 h-3.5 w-px shrink-0 bg-line-strong" />}
                <span className="truncate" title={f}>
                  {f}
                </span>
              </span>
            ))}
          </p>
        )}
        <p className="mt-0.5 truncate text-xs text-muted">
          {job.sources.join(", ")}
          <span aria-hidden> · </span>
          <TimeLabel iso={job.first_seen_at} prefix="first seen " />
        </p>
      </div>

      <div className="col-span-2 flex items-center gap-3 sm:col-span-1 sm:w-36 sm:flex-col sm:items-end sm:gap-1.5">
        <PriorityBadge priority={job.priority} />
        <StatusSelect jobId={job.id} initial={job.status} label={label} />
        <OpenListing url={job.url} label={label} />
        {hasAdzuna(job.sources) && <AdzunaCredit />}
      </div>
    </li>
  );
}

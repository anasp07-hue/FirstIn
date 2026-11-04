import Link from "next/link";
import { notFound } from "next/navigation";
import { ArrowLeft } from "lucide-react";
import { AdzunaCredit } from "@/components/adzuna-credit";
import { PriorityBadge } from "@/components/badges";
import { NotesEditor } from "@/components/notes-editor";
import { OpenListing } from "@/components/open-listing";
import { RescoreButton } from "@/components/rescore-button";
import { ScoreBreakdown } from "@/components/score-breakdown";
import { ApiErrorPanel, InlineApiError } from "@/components/states";
import { StatusSelect } from "@/components/status-select";
import { TailoredResume } from "@/components/tailored-resume";
import { TailoringGuide } from "@/components/tailoring-guide";
import { TimeLabel } from "@/components/time-label";
import { getJob, getTailoredResume, getTailoredResumes, getTailoringGuide } from "@/lib/api/data";
import { employmentLabel, exactTime, safeBackPath } from "@/lib/format";

export async function generateMetadata({ params }: PageProps<"/jobs/[id]">) {
  const id = Number((await params).id);
  if (!Number.isInteger(id)) return { title: "Job" };
  const job = await getJob(id);
  return { title: job.ok ? `${job.data.title} – ${job.data.company}` : "Job" };
}

export default async function JobPage({ params, searchParams }: PageProps<"/jobs/[id]">) {
  const id = Number((await params).id);
  const back = safeBackPath((await searchParams).back);
  if (!Number.isInteger(id) || id < 1) notFound();

  // In parallel; the guide and tailored resumes are optional, so a failure stays in its section.
  const [result, guide, versions] = await Promise.all([
    getJob(id),
    getTailoringGuide(id),
    getTailoredResumes(id),
  ]);
  const latest =
    versions.ok && versions.data.length > 0 ? await getTailoredResume(versions.data[0].id) : null;
  if (!result.ok) {
    if (result.error.kind === "http" && result.error.status === 404) notFound();
    return (
      <div className="p-4 pt-6">
        <ApiErrorPanel error={result.error} what="The job" />
      </div>
    );
  }
  const job = result.data;
  const label = `${job.title} at ${job.company}`;
  const facts = [
    job.remote === true ? "Remote" : job.remote === false ? "On-site" : null,
    employmentLabel(job.employment_type),
    job.location,
    job.salary_min || job.salary_max
      ? `${job.salary_currency ?? ""} ${[job.salary_min, job.salary_max]
          .filter(Boolean)
          .map((n) => n!.toLocaleString("en-US"))
          .join("–")}`.trim()
      : null,
  ].filter((f): f is string => Boolean(f));
  const listings = job.links;

  return (
    <article className="px-4 pt-4 pb-12">
      <Link href={back} className="inline-flex items-center gap-1 text-[13px] text-muted hover:text-ink">
        <ArrowLeft size={14} aria-hidden /> Back to list
      </Link>

      <header className="mt-3 flex flex-wrap items-start justify-between gap-3 border-b border-line pb-4">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold">{job.title}</h1>
          <p className="mt-0.5 text-[15px]">{job.company}</p>
          <p className="mt-0.5 text-muted">{facts.join("  |  ")}</p>
          <p className="mt-1 text-xs text-muted">
            {job.posted_at ? <TimeLabel iso={job.posted_at} prefix="Posted " /> : "No posted date"}
            <span aria-hidden> · </span>
            <TimeLabel iso={job.first_seen_at} prefix="first seen " />
            {job.closed_at && (
              <>
                <span aria-hidden> · </span>
                <span title={exactTime(job.closed_at)}>No longer listed</span>
              </>
            )}
          </p>
        </div>
        <div className="flex items-center gap-3">
          <PriorityBadge priority={job.score?.priority ?? null} />
          <StatusSelect jobId={job.id} initial={job.application.status} label={label} />
          <OpenListing url={listings.find((l) => !l.closed)?.url ?? listings[0]?.url ?? null} label={label} />
        </div>
      </header>

      <div className="mt-6 grid gap-8 lg:grid-cols-[minmax(0,1fr)_380px]">
        <div className="min-w-0 space-y-8">
          <section aria-labelledby="guide-h" className="max-w-[68ch] border-b border-line pb-8">
            <h2 id="guide-h" className="mb-1 font-semibold">
              Tailoring guide
            </h2>
            {guide.ok ? (
              <TailoringGuide jobId={job.id} data={guide.data} />
            ) : (
              <InlineApiError error={guide.error} what="The tailoring guide" />
            )}
          </section>

          <section aria-labelledby="tailored-h" className="max-w-[68ch] border-b border-line pb-8">
            <h2 id="tailored-h" className="mb-1 font-semibold">
              Tailored resume
            </h2>
            {!versions.ok ? (
              <InlineApiError error={versions.error} what="Your tailored resumes" />
            ) : latest && !latest.ok ? (
              <InlineApiError error={latest.error} what="The latest tailored resume" />
            ) : (
              // Keyed by job: one job's versions must never show on another's page.
              <TailoredResume
                key={job.id}
                jobId={job.id}
                initialVersions={versions.data}
                initialResume={latest?.ok ? latest.data : null}
              />
            )}
          </section>

          <section aria-labelledby="desc-h">
            <h2 id="desc-h" className="mb-2 font-semibold">
              Description
            </h2>
            {/* Plain text in a React text node: React escapes it, so literal <script> stays text. */}
            <div className="max-w-[68ch] text-[14px] leading-relaxed whitespace-pre-wrap break-words">
              {job.description || "The listing has no description."}
            </div>
          </section>
        </div>

        <aside className="space-y-8">
          {job.score ? (
            <ScoreBreakdown score={job.score} />
          ) : (
            <div className="space-y-2">
              <p className="text-muted">Not scored yet.</p>
              <RescoreButton />
            </div>
          )}

          <section aria-labelledby="app-h" className="space-y-4">
            <h2 id="app-h" className="font-semibold">
              Application
            </h2>
            {job.application.applied_at && (
              <p className="text-muted">
                <TimeLabel iso={job.application.applied_at} prefix="Applied " />
              </p>
            )}
            <NotesEditor jobId={job.id} initial={job.application.notes} />
          </section>

          <section aria-labelledby="links-h">
            <h2 id="links-h" className="mb-1 font-semibold">
              Listed on
            </h2>
            <ul className="divide-y divide-line border-y border-line">
              {listings.map((l) => (
                <li key={l.url} className="flex items-center justify-between gap-2 py-1.5">
                  <span className="min-w-0 truncate">
                    {l.source} / {l.board}
                    {l.closed && <span className="text-muted"> (closed)</span>}
                  </span>
                  <span className="flex shrink-0 items-center gap-3">
                    {l.source === "adzuna" && <AdzunaCredit />}
                    <OpenListing url={l.url} label={`${label} on ${l.source}`} />
                  </span>
                </li>
              ))}
            </ul>
            {job.dashboards.length > 0 && (
              <p className="mt-3 text-muted">
                In{" "}
                {job.dashboards.map((d, i) => (
                  <span key={d.id}>
                    {i > 0 && ", "}
                    <Link href={`/d/${d.id}`} className="text-accent hover:underline">
                      {d.name}
                    </Link>
                  </span>
                ))}
              </p>
            )}
          </section>
        </aside>
      </div>
    </article>
  );
}

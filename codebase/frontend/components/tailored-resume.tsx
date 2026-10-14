"use client";

import { useState } from "react";
import { Download, Loader2 } from "lucide-react";
import { API_URL, api } from "@/lib/api/client";
import { detailMessage } from "@/lib/api/errors";
import type {
  AtsReport,
  Change,
  TailorOut,
  TailoredResume as Resume,
  TailoredResumeSummary,
} from "@/lib/api/types";
import { TimeLabel } from "./time-label";

type Notice =
  | { kind: "rejected"; problems: TailorOut["problems"] }
  | { kind: "error"; message: string }
  | null;

/**
 * Auto-tailor (spec FR-14 to FR-19): the local model picks and orders the user's bullets, every fact
 * comes from the master resume, and each run is kept as a version with its PDF, DOCX and ATS check.
 * Model and listing text is only ever rendered as React text: no HTML, no markdown, no links.
 */
export function TailoredResume({
  jobId,
  initialVersions,
  initialResume,
}: {
  jobId: number;
  initialVersions: TailoredResumeSummary[];
  initialResume: Resume | null;
}) {
  const [versions, setVersions] = useState(initialVersions);
  const [resume, setResume] = useState(initialResume);
  const [busy, setBusy] = useState<"tailoring" | "loading" | null>(null);
  const [notice, setNotice] = useState<Notice>(null);

  async function tailor() {
    setBusy("tailoring");
    setNotice(null);
    try {
      const { data, error, response } = await api.POST("/jobs/{job_id}/tailor", {
        params: { path: { job_id: jobId } },
      });
      if (data?.resume) {
        const made = data.resume;
        setResume(made);
        setVersions((old) => [made, ...old]);
      } else if (data) {
        setNotice({ kind: "rejected", problems: data.problems });
      } else if (response.status === 409) {
        setNotice({
          kind: "error",
          message:
            "The local model is busy with something else (Explain more or another tailoring, maybe in another tab). Try again when it finishes.",
        });
      } else {
        setNotice({ kind: "error", message: detailMessage(error) });
      }
    } catch {
      setNotice({ kind: "error", message: "Could not reach the backend. It may have stopped." });
    } finally {
      setBusy(null);
    }
  }

  async function show(id: number) {
    setBusy("loading");
    setNotice(null);
    try {
      const { data, error } = await api.GET("/resumes/{resume_id}", {
        params: { path: { resume_id: id } },
      });
      if (data) setResume(data);
      else setNotice({ kind: "error", message: detailMessage(error) });
    } catch {
      setNotice({ kind: "error", message: "Could not reach the backend. It may have stopped." });
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <p className="max-w-[60ch] text-muted">
          {busy === "tailoring"
            ? "Choosing bullets, then making and checking the files. You can read the rest of the page meanwhile."
            : "The local model picks and orders your bullets for this listing. Every fact comes from your master resume, and anything it adds is put back as you wrote it. Nothing leaves this computer."}
        </p>
        <div className="flex flex-wrap items-center gap-2">
          {versions.length > 0 && (
            <>
              <label htmlFor="tailored-version" className="text-xs text-muted">
                Version
              </label>
              <select
                id="tailored-version"
                className="field"
                value={resume?.id ?? ""}
                disabled={busy !== null}
                onChange={(e) => show(Number(e.target.value))}
              >
                {versions.map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.version} · {versionTime(v.created_at)}
                  </option>
                ))}
              </select>
            </>
          )}
          <button type="button" className="btn btn-primary" onClick={tailor} disabled={busy !== null}>
            {busy === "tailoring" && <Loader2 size={14} className="spin" aria-hidden />}
            {busy === "tailoring"
              ? "Tailoring… (30–90 s)"
              : versions.length > 0
                ? "Tailor again"
                : "Tailor resume"}
          </button>
        </div>
      </div>

      <div aria-live="polite" className="empty:hidden">
        {notice && <NoticePanel notice={notice} />}
      </div>

      {resume && (
        <div className={`space-y-6 ${busy === "loading" ? "opacity-60" : ""}`} aria-busy={busy === "loading"}>
          {resume.resume_current === false && (
            <p className="border border-line-strong bg-sunken px-3 py-2.5 text-[13px]">
              Version {resume.version} was made from an older version of your master resume. Its
              files show your resume as it was then.
            </p>
          )}
          <Files resume={resume} />
          <AtsPanel report={resume.ats} />
          <WordsPanel resume={resume} />
          <Changes changes={resume.changes} />
          <p className="text-xs text-muted">
            Summary, education, the skills order and every title, company and date come from your
            master resume. Read the file before you send it.
          </p>
        </div>
      )}
    </div>
  );
}

/** "Oct 12, 4:30 PM": short enough for the picker; the exact time is in the files line. */
function versionTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function NoticePanel({ notice }: { notice: NonNullable<Notice> }) {
  if (notice.kind === "error") {
    return (
      <p role="alert" className="max-w-xl border border-line-strong bg-surface px-3 py-2.5 text-[13px]">
        <span className="font-medium">Not tailored.</span> <span className="text-muted">{notice.message}</span>
      </p>
    );
  }
  const steered = notice.problems.some((p) => p.kind === "steered");
  return (
    <div role="alert" className="max-w-xl space-y-1.5 border border-line-strong bg-surface px-3 py-2.5 text-[13px]">
      <p className="font-medium">
        {steered
          ? "No resume was made. The listing tried to steer the model."
          : "No resume was made. The model's reply couldn't be used."}
      </p>
      <ul className="space-y-0.5 text-muted">
        {notice.problems.slice(0, 5).map((p, i) => (
          <li key={i} className="break-words">
            {p.message}
          </li>
        ))}
      </ul>
      <p className="text-xs text-muted">Nothing was saved; earlier versions are unchanged. You can try again.</p>
    </div>
  );
}

function Files({ resume }: { resume: Resume }) {
  const pdf = resume.files.find((f) => f.format === "pdf");
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border border-line bg-surface px-3.5 py-3">
      {resume.files.map((file) =>
        file.available ? (
          <a
            key={file.format}
            className="btn"
            href={`${API_URL}/resumes/${resume.id}/download?format=${file.format}`}
            download={file.download_name}
          >
            <Download size={14} aria-hidden />
            Download {file.format.toUpperCase()}
          </a>
        ) : (
          <span key={file.format} className="text-xs text-muted">
            No {file.format.toUpperCase()} (it couldn&apos;t be made)
          </span>
        ),
      )}
      <span className="min-w-0 text-xs break-words text-muted">
        {pdf?.available && <>Saved as {pdf.download_name} · </>}
        made by {resume.model} <TimeLabel iso={resume.created_at} />
      </span>
    </div>
  );
}

function Badge({ ok, children }: { ok: boolean; children: React.ReactNode }) {
  const tone = ok ? "bg-high-soft text-high border-high/40" : "bg-medium-soft text-medium border-medium/40";
  return (
    <span className={`inline-flex h-5 items-center rounded-sm border px-1.5 text-xs font-medium ${tone}`}>
      {children}
    </span>
  );
}

function AtsPanel({ report }: { report: AtsReport }) {
  return (
    <div className="space-y-2">
      <div>
        <h3 className="text-[13px] font-medium">ATS check</h3>
        <p className="text-xs text-muted">The text read back out of each file, the way an ATS parser reads it.</p>
      </div>
      <ul className="divide-y divide-line border-y border-line">
        {report.checks.map((check) => (
          <li key={check.format} className="py-2">
            <div className="flex items-center justify-between gap-3">
              <span>{check.format.toUpperCase()}</span>
              <Badge ok={check.passed}>
                {check.passed ? "Passed" : "Failed"}
                {check.pages ? ` · ${check.pages} page${check.pages === 1 ? "" : "s"}` : ""}
              </Badge>
            </div>
            {[...check.failures.map((f) => f.message), ...check.warnings].map((m, i) => (
              <p key={i} className="mt-1 text-xs break-words text-muted">
                {m}
              </p>
            ))}
          </li>
        ))}
      </ul>
      {report.checks.every((c) => c.passed) && (
        <p className="text-[13px]">
          Every heading, role, date and bullet came back in order; name and email are at the top.
        </p>
      )}
    </div>
  );
}

function WordsPanel({ resume }: { resume: Resume }) {
  const phrases = resume.ats.phrases;
  const exact = phrases.filter((p) => p.exact).map((p) => p.skill);
  const different = phrases
    .filter((p) => !p.exact && p.found_as.length > 0)
    .map((p) => `${p.listing_wording} (file says ${p.found_as.join(", ")})`);
  const missing = phrases.filter((p) => p.found_as.length === 0).map((p) => p.listing_wording);
  const flags = resume.ats.flags.filter((f) => f.status !== "n/a");
  const pct = (v: number | null | undefined) => (v === null || v === undefined ? "n/a" : `${Math.round(v * 100)}%`);
  const rows: [string, string][] = [
    ["Used as the listing says", exact.join(", ") || "none"],
    ...(different.length ? [["Worded differently", different.join("; ")] as [string, string]] : []),
    ...(missing.length ? [["In your resume, not this file", missing.join(", ")] as [string, string]] : []),
    ["Skill coverage", `${pct(resume.coverage_before)} before · ${pct(resume.coverage_after)} after`],
    ["Requirements", flags.map((f) => `${f.name} ${f.status}`).join(" · ") || "none apply"],
  ];
  return (
    <div className="space-y-2">
      <div>
        <h3 className="text-[13px] font-medium">The listing&apos;s words</h3>
        <p className="text-xs text-muted">ATS searches are often exact: “Postgres” doesn&apos;t find “PostgreSQL”.</p>
      </div>
      <dl className="divide-y divide-line border-y border-line">
        {rows.map(([term, value]) => (
          <div key={term} className="grid gap-x-4 gap-y-0.5 py-2 sm:grid-cols-[13rem_minmax(0,1fr)]">
            <dt>{term}</dt>
            <dd className="min-w-0 break-words text-muted">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

const STATUS: Record<Change["status"], string> = {
  kept: "Kept",
  reworded: "Reworded",
  reverted: "Put back",
  left_out: "Left out",
};

function Changes({ changes }: { changes: Change[] }) {
  const bullets = changes.filter((c) => c.kind === "bullet");
  const count = (s: Change["status"]) => bullets.filter((c) => c.status === s).length;
  // Groups in order: each role's bullets, then each project with its bullets. Grouped by the
  // source id ("E1" of "E1.3"), not the heading: two stints at one company are two groups.
  const groups: { key: string; title: string; project?: Change; items: Change[] }[] = [];
  for (const change of changes) {
    const key = change.source.split(".")[0];
    if (change.kind === "project") {
      groups.push({ key, title: change.heading, project: change, items: [] });
    } else {
      const last = groups[groups.length - 1];
      if (last && last.key === key) last.items.push(change);
      else groups.push({ key, title: change.heading, items: [change] });
    }
  }
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4">
        <h3 className="text-[13px] font-medium">What changed</h3>
        <span className="text-xs text-muted">
          {count("kept")} kept · {count("reworded")} reworded · {count("reverted")} put back ·{" "}
          {count("left_out")} left out
        </span>
      </div>
      {groups.map((group) => (
        <div key={group.key} className="space-y-1.5">
          <div className="font-semibold">
            {group.project ? `Project: ${group.title}` : group.title}
            {group.project && (
              <span className="ml-2 text-xs font-normal text-muted">{projectNote(group.project)}</span>
            )}
          </div>
          {group.items.length > 0 && (
            <ol className="border-t border-line">
              {group.items.map((c) => (
                <ChangeRow key={c.source} change={c} />
              ))}
            </ol>
          )}
        </div>
      ))}
    </div>
  );
}

function projectNote(project: Change): string {
  if (project.status === "left_out") return "left out";
  if (project.now === 1 && project.was !== 1) return "now first";
  if (project.now !== null && project.now !== project.was) return `now #${project.now}, was #${project.was}`;
  return "kept";
}

function ChangeRow({ change: c }: { change: Change }) {
  const reverted = c.status === "reverted";
  const moved =
    c.now !== null && c.now !== c.was ? (c.now < c.was ? ` · moved up from #${c.was}` : ` · now #${c.now}`) : "";
  return (
    <li
      className={`grid grid-cols-[6.5rem_minmax(0,1fr)] gap-3 border-b border-line py-2.5 ${
        reverted ? "-mx-3 bg-medium-soft px-3" : ""
      }`}
    >
      <span
        className={`text-xs ${
          c.status === "reworded"
            ? "font-medium text-accent"
            : reverted
              ? "font-medium text-medium"
              : "text-muted"
        }`}
      >
        {STATUS[c.status]}
        {moved}
      </span>
      <div className="min-w-0 space-y-1 break-words">
        {c.status === "reworded" && <p className="text-muted line-through decoration-line-strong">{c.before}</p>}
        <p className={c.status === "left_out" ? "text-muted" : ""}>{c.after ?? c.before}</p>
        {reverted && (
          <p className="text-xs">
            The model wrote “{c.wrote}”. Caught: {c.caught.map(reason).join(", ")}, not in this bullet,
            so your wording was kept.
          </p>
        )}
      </div>
    </li>
  );
}

function reason(v: Change["caught"][number]): string {
  switch (v.kind) {
    case "skill":
      return `the skill ${v.found}`;
    case "number":
      return `the number “${v.found}”`;
    case "claim":
      return `“${v.found}”`;
    case "link":
      return "a link";
    case "company":
      return "the hiring company";
    case "clause":
      return `the words “${v.found}”`;
    case "character":
      return "an unusual character";
    default:
      return `the name ${v.found}`;
  }
}

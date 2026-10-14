import type { ReactNode } from "react";
import { ArrowUp } from "lucide-react";
import type { TailoringGuide as Guide, TailoringGuideOut } from "@/lib/api/types";
import { cap } from "@/lib/format";
import { ExplainMore } from "./explain-more";
import { RescoreButton } from "./rescore-button";

/**
 * What to change in the resume for this listing (spec FR-13b). Everything here is computed from the
 * master resume and the listing by rules; nothing is added to the resume. Every string is rendered
 * as React text, so listing or resume content can't inject markup.
 */
export function TailoringGuide({ jobId, data }: { jobId: number; data: TailoringGuideOut }) {
  const g = data.guide;
  const noSkills = g.matched.length === 0 && g.gaps.length === 0;

  return (
    <div className="space-y-6">
      <div>
        <p className="text-muted">From your master resume. Nothing here is added to it.</p>
        {data.score_current === false && (
          <div className="mt-2 flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
            <p className="text-xs text-muted">
              The match score on this page is out of date: your resume, the config or the listing
              changed since, or it was scored while embeddings weren&apos;t available.
            </p>
            <RescoreButton />
          </div>
        )}
      </div>

      {noSkills ? (
        <p className="text-muted">The listing doesn&apos;t name any skills this app recognizes.</p>
      ) : g.matched.length === 0 ? (
        <p className="text-muted">
          Your master resume doesn&apos;t show any of the skills the listing names.
        </p>
      ) : null}
      {/* Ranked by skills and by the words each line shares with the listing, so lines show up
          even when the listing names no skill this app knows. */}
      <Bullets roles={g.bullets} />
      <Projects projects={g.projects} />
      {g.matched.length > 0 && (
        <>
          <Wording items={g.wording} />
          <SkillsOrder categories={g.skills_order} />
          <Locations matched={g.matched} />
        </>
      )}

      <Gaps gaps={g.gaps} />

      {/* Keyed by job: a result written for one listing must never show on another. */}
      <ExplainMore key={jobId} jobId={jobId} />
    </div>
  );
}

function Part({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <div>
      <h3 className="text-[13px] font-medium">{title}</h3>
      {note && <p className="text-xs text-muted">{note}</p>}
      <div className="mt-1.5">{children}</div>
    </div>
  );
}

/** "now #3" when the suggested place differs from where the item sits in the resume today. */
function Moved({ now, suggested, what }: { now: number; suggested: number; what: string }) {
  if (now === suggested) return null;
  return (
    <span
      className="inline-flex items-center gap-0.5 text-xs whitespace-nowrap text-muted"
      title={`Currently ${what} ${now}`}
    >
      {now > suggested && <ArrowUp size={12} aria-hidden />}
      now #{now}
    </span>
  );
}

function RankRow({
  rank,
  children,
  moved,
}: {
  rank: number;
  children: ReactNode;
  moved: ReactNode;
}) {
  return (
    <li className="grid grid-cols-[1.25rem_minmax(0,1fr)_auto] gap-x-2 py-2">
      <span className="text-muted" aria-hidden>
        {rank}
      </span>
      <div className="min-w-0 break-words">{children}</div>
      {moved}
    </li>
  );
}

/**
 * Why a line ranks: the listing's skills it shows, other words it shares with the listing, and
 * (when embeddings are running) how close it is in meaning.
 */
function WhyLine({
  skills,
  matches,
  meaning,
}: {
  skills: string[];
  matches: string[];
  meaning: number | null;
}) {
  const parts = [
    skills.length > 0 ? `Shows ${skills.join(", ")}` : null,
    matches.length > 0 ? `Matches ${matches.join(", ")}` : null,
    meaning !== null && meaning >= 0.5 ? "Close in meaning to the listing" : null,
  ].filter(Boolean);
  return <p className="mt-0.5 text-xs text-muted">{parts.join(" · ")}</p>;
}

function Bullets({ roles }: { roles: Guide["bullets"] }) {
  return (
    <Part
      title="Bullets to lead with"
      note="Per role, the bullets closest to the listing (its skills, its words and, when the local model is running, its meaning), most relevant first."
    >
      {roles.length === 0 ? (
        <p className="text-muted">No experience bullet shares anything with the listing.</p>
      ) : (
        <div className="space-y-3">
          {roles.map((role) => {
            const inPlace = role.bullets.every((b, i) => b.position === i + 1);
            return (
              <div key={role.ref}>
                <h4 className="text-[13px]">
                  {role.role}
                  {inPlace && <span className="text-muted"> · already in this order</span>}
                </h4>
                <ol className="divide-y divide-line border-y border-line">
                  {role.bullets.map((b, i) => (
                    <RankRow
                      key={b.ref}
                      rank={i + 1}
                      moved={<Moved now={b.position} suggested={i + 1} what="bullet" />}
                    >
                      <p>{b.text}</p>
                      <WhyLine skills={b.skills} matches={b.matches ?? []} meaning={b.meaning ?? null} />
                    </RankRow>
                  ))}
                </ol>
              </div>
            );
          })}
        </div>
      )}
    </Part>
  );
}

function Projects({ projects }: { projects: Guide["projects"] }) {
  if (projects.length === 0) return null;
  return (
    <Part
      title="Projects to lead with"
      note="Most relevant first, counting the name and every bullet (skills, then words)."
    >
      <ol className="divide-y divide-line border-y border-line">
        {projects.map((p, i) => (
          <RankRow
            key={p.ref}
            rank={i + 1}
            moved={<Moved now={p.position} suggested={i + 1} what="project" />}
          >
            <p className="font-medium">{p.name}</p>
            <WhyLine skills={p.skills} matches={p.matches ?? []} meaning={p.meaning ?? null} />
          </RankRow>
        ))}
      </ol>
    </Part>
  );
}

function Wording({ items }: { items: Guide["wording"] }) {
  if (items.length === 0) return null;
  return (
    <Part
      title="Wording to align"
      note="Resume screeners often match exact phrases, so the listing's words are the safer choice."
    >
      <table className="w-full border-y border-line text-left">
        <thead>
          <tr className="text-xs text-muted">
            <th scope="col" className="w-1/2 py-1.5 font-medium">
              Listing says
            </th>
            <th scope="col" className="py-1.5 font-medium">
              Your resume says
            </th>
          </tr>
        </thead>
        <tbody>
          {items.map((w) => (
            <tr key={w.skill} className="border-t border-line align-top">
              <td className="py-1.5 pr-3 break-words">{w.listing_says}</td>
              <td className="py-1.5 break-words text-muted">{w.resume_says.join(", ")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Part>
  );
}

function SkillsOrder({ categories }: { categories: Guide["skills_order"] }) {
  const changed = categories.filter((c) => c.changed);
  if (changed.length === 0) return null;
  return (
    <Part title="Suggested skills order" note="Within each category, the listing's skills first.">
      <dl className="divide-y divide-line border-y border-line">
        {changed.map((c) => (
          <div key={c.category} className="grid grid-cols-[minmax(0,9rem)_minmax(0,1fr)] gap-x-3 py-1.5">
            <dt className="break-words text-muted">{cap(c.category)}</dt>
            <dd className="break-words">{c.items.join(", ")}</dd>
          </div>
        ))}
      </dl>
    </Part>
  );
}

/** Collapsed by default: the score panel already lists the matched skills; this adds where they are. */
function Locations({ matched }: { matched: Guide["matched"] }) {
  return (
    <details>
      <summary className="w-fit cursor-pointer text-[13px] font-medium">
        Where your matching skills appear <span className="font-normal text-muted">({matched.length})</span>
      </summary>
      <dl className="mt-1.5 divide-y divide-line border-y border-line">
        {matched.map((m) => (
          <div key={m.skill} className="grid grid-cols-[minmax(0,9rem)_minmax(0,1fr)] gap-x-3 py-1.5">
            <dt className="break-words">
              {m.skill}
              <span className="block text-xs text-muted">
                {m.tier === "required" ? "Required" : "Nice to have"}
              </span>
            </dt>
            <dd className="text-muted">
              <ul>
                {m.found_in.map((loc) => (
                  <li key={loc.ref} className="break-words">
                    {loc.label}
                  </li>
                ))}
              </ul>
            </dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

/** Neutral on purpose: gaps are shown so the user can see them, never as something to add. */
function Gaps({ gaps }: { gaps: string[] }) {
  if (gaps.length === 0) return null;
  return (
    <Part
      title="Asked for, not shown on your resume"
      note="The listing asks for these; your master resume doesn't show them."
    >
      <p className="break-words">{gaps.join(", ")}</p>
    </Part>
  );
}

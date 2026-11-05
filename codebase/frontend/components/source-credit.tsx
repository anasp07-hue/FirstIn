import { sourceLabel } from "@/lib/sources";

/**
 * Credits some job sources' terms ask for wherever their jobs are shown:
 * - Adzuna: every advert labelled "Adzuna", at least 116×23 px, linked to adzuna.com.
 * - Remote OK: name "Remote OK" as the source and link back (a plain link: no logo, no nofollow).
 * - Himalayas: a visible link to himalayas.app as the source.
 * - SimplifyJobs and Hacker News: no terms ask for it; credited because their lists are
 *   community work (the job's own link is the employer's page or the HN post).
 * The job's own link (to the listing on that site) is the "Open listing" button next to it.
 */
const CREDITS: Record<string, { label: string; href: string; site: string; minWidth?: string }> = {
  adzuna: {
    label: "Jobs by Adzuna", // the wording Adzuna's terms ask for
    href: "https://www.adzuna.com",
    site: "adzuna.com",
    minWidth: "min-w-[116px]",
  },
  remoteok: { label: `via ${sourceLabel("remoteok")}`, href: "https://remoteok.com", site: "remoteok.com" },
  himalayas: { label: `via ${sourceLabel("himalayas")}`, href: "https://himalayas.app", site: "himalayas.app" },
  simplify: {
    label: `via ${sourceLabel("simplify")}`,
    href: "https://github.com/SimplifyJobs",
    site: "github.com",
  },
  hn: {
    label: `via ${sourceLabel("hn")}`,
    href: "https://news.ycombinator.com/submitted?id=whoishiring",
    site: "news.ycombinator.com",
  },
};

export function SourceCredit({ source }: { source: string }) {
  if (!Object.hasOwn(CREDITS, source)) return null;
  const credit = CREDITS[source];
  return (
    <a
      href={credit.href}
      target="_blank"
      rel="noopener noreferrer"
      aria-label={`${credit.label} (opens ${credit.site} in a new tab)`}
      className={`inline-flex h-[23px] items-center justify-center rounded-sm border border-line px-2 text-xs text-muted hover:border-line-strong hover:text-ink ${credit.minWidth ?? ""}`}
    >
      {credit.label}
    </a>
  );
}

/** One credit per source of a job that needs one (none for company boards). */
export function SourceCredits({ sources }: { sources: string[] }) {
  return (
    <>
      {sources
        .filter((source) => Object.hasOwn(CREDITS, source))
        .map((source) => (
          <SourceCredit key={source} source={source} />
        ))}
    </>
  );
}

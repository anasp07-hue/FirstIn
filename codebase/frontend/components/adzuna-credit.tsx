/**
 * Adzuna's API terms ask that every advert from it shown is labelled "Adzuna", at least 116×23 px,
 * linked to adzuna.com. Shown on any job that has an Adzuna listing.
 */
export function AdzunaCredit() {
  return (
    <a
      href="https://www.adzuna.com"
      target="_blank"
      rel="noopener noreferrer"
      aria-label="Jobs by Adzuna (opens adzuna.com in a new tab)"
      className="inline-flex h-[23px] min-w-[116px] items-center justify-center rounded-sm border border-line px-2 text-xs text-muted hover:border-line-strong hover:text-ink"
    >
      Jobs by Adzuna
    </a>
  );
}

export function hasAdzuna(sources: string[]): boolean {
  return sources.includes("adzuna");
}

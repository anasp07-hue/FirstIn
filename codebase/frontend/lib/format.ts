const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

export function relativeTime(iso: string, now = Date.now()): string {
  const diff = now - new Date(iso).getTime();
  if (diff < 0) return "upcoming";
  if (diff < HOUR) return `${Math.max(1, Math.floor(diff / MINUTE))}m ago`;
  if (diff < DAY) return `${Math.floor(diff / HOUR)}h ago`;
  const days = Math.floor(diff / DAY);
  if (days < 60) return `${days}d ago`;
  if (days < 365) return `${Math.floor(days / 30)}mo ago`;
  return `${Math.floor(days / 365)}y ago`;
}

const exact = new Intl.DateTimeFormat("en-US", {
  year: "numeric",
  month: "short",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  timeZone: "UTC",
  timeZoneName: "short",
});

export function exactTime(iso: string): string {
  return exact.format(new Date(iso));
}

const EMPLOYMENT: Record<string, string> = {
  full_time: "Full-time",
  part_time: "Part-time",
  internship: "Internship",
  contract: "Contract",
  temporary: "Temporary",
};

export function employmentLabel(value: string | null): string | null {
  if (!value) return null;
  return EMPLOYMENT[value] ?? value.replace(/[_-]/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

/** Listing URLs come from public job boards, so only http(s) is ever turned into a link. */
export function safeHttpUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.href : null;
  } catch {
    return null;
  }
}

/** Only same-site paths are allowed as a "back" target, so a crafted link can't redirect elsewhere. */
export function safeBackPath(value: string | string[] | undefined): string {
  const v = Array.isArray(value) ? value[0] : value;
  if (!v || !v.startsWith("/")) return "/";
  // Parse rather than pattern-match: browsers drop tabs and newlines, so "/\t/evil.com" means "//evil.com".
  try {
    const parsed = new URL(v, "http://local.invalid");
    return parsed.origin === "http://local.invalid" ? parsed.pathname + parsed.search + parsed.hash : "/";
  } catch {
    return "/";
  }
}

export function cap(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

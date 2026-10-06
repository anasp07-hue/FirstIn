import { ExternalLink } from "lucide-react";
import { safeHttpUrl } from "@/lib/format";

export function OpenListing({ url, label }: { url: string | null; label: string }) {
  const href = safeHttpUrl(url);
  if (!href) return <span className="text-xs text-muted">No listing link</span>;
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      aria-label={`Open listing for ${label} (new tab)`}
      className="inline-flex items-center gap-1 text-[13px] font-medium text-accent hover:underline"
    >
      Open listing <ExternalLink size={13} aria-hidden />
    </a>
  );
}

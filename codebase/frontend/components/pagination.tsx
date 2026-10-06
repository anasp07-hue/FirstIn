import Link from "next/link";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { toSearchString, type JobFilters } from "@/lib/job-query";

export function Pagination({
  basePath,
  filters,
  pages,
  total,
}: {
  basePath: string;
  filters: JobFilters;
  pages: number;
  total: number;
}) {
  if (pages <= 1) return null;
  const href = (page: number) => `${basePath}?${toSearchString({ ...filters, page })}`;
  const link = "btn h-8";
  return (
    <nav aria-label="Pages" className="flex items-center justify-between px-4 py-4 text-muted">
      <span>
        Page {filters.page} of {pages} ({total} jobs)
      </span>
      <span className="flex gap-2">
        {filters.page > 1 ? (
          <Link className={link} href={href(filters.page - 1)} rel="prev">
            <ChevronLeft size={14} aria-hidden /> Previous
          </Link>
        ) : (
          <span className={`${link} opacity-50`} aria-disabled>
            <ChevronLeft size={14} aria-hidden /> Previous
          </span>
        )}
        {filters.page < pages ? (
          <Link className={link} href={href(filters.page + 1)} rel="next">
            Next <ChevronRight size={14} aria-hidden />
          </Link>
        ) : (
          <span className={`${link} opacity-50`} aria-disabled>
            Next <ChevronRight size={14} aria-hidden />
          </span>
        )}
      </span>
    </nav>
  );
}

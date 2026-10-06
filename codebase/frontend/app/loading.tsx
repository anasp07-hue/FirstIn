import { JobRowsSkeleton } from "@/components/states";

export default function Loading() {
  return (
    <div aria-busy="true" aria-label="Loading">
      <div className="px-4 pt-5 pb-3">
        <div className="skeleton h-6 w-48" />
        <div className="skeleton mt-2 h-4 w-72" />
      </div>
      <div className="px-4 py-3">
        <div className="skeleton h-8 w-full max-w-2xl" />
      </div>
      <JobRowsSkeleton />
    </div>
  );
}

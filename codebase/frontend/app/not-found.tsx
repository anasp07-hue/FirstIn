import Link from "next/link";
import { EmptyState } from "@/components/states";

export default function NotFound() {
  return (
    <EmptyState
      title="Not found"
      action={
        <Link href="/" className="btn">
          Back to all jobs
        </Link>
      }
    >
      That dashboard or job doesn&apos;t exist. It may have been deleted.
    </EmptyState>
  );
}

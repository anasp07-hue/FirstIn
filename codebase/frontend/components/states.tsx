"use client";

import { useRouter } from "next/navigation";
import Link from "next/link";
import { useTransition, type ReactNode } from "react";
import { RefreshCw } from "lucide-react";
import { API_URL } from "@/lib/api/client";
import type { ApiError } from "@/lib/api/errors";

export function RetryButton() {
  const router = useRouter();
  const [pending, start] = useTransition();
  return (
    <button type="button" className="btn" disabled={pending} onClick={() => start(() => router.refresh())}>
      <RefreshCw size={14} aria-hidden className={pending ? "spin" : ""} /> Retry
    </button>
  );
}

/** What failed and what to do. A dead backend is the common case, so it gets the start command. */
export function ApiErrorPanel({ error, what }: { error: ApiError; what: string }) {
  return (
    <div role="alert" className="max-w-xl border border-line-strong bg-surface p-5">
      {error.kind === "unreachable" ? (
        <>
          <h2 className="font-semibold">Can&apos;t reach the backend</h2>
          <p className="mt-1 text-muted">
            {what} needs the API at <code className="text-ink">{API_URL}</code>. Start it from the
            repo root:
          </p>
          <pre className="mt-3 overflow-x-auto rounded-sm bg-sunken p-3 text-[13px]">
            cd codebase/backend{"\n"}uv run fastapi dev app/main.py
          </pre>
          <p className="mt-3 text-xs text-muted">
            To use another address, set NEXT_PUBLIC_API_URL (see .env.example in the frontend).
          </p>
        </>
      ) : (
        <>
          <h2 className="font-semibold">{what} failed to load</h2>
          <p className="mt-1 text-muted">
            The API answered with {error.status}: {error.message}
          </p>
        </>
      )}
      <div className="mt-4">
        <RetryButton />
      </div>
    </div>
  );
}

/** The same message as ApiErrorPanel, sized for one section of a page that otherwise loaded. */
export function InlineApiError({ error, what }: { error: ApiError; what: string }) {
  return (
    <div role="alert" className="max-w-xl border border-line-strong bg-surface px-3 py-2.5 text-[13px]">
      <p>
        <span className="font-medium">{what} failed to load.</span>{" "}
        <span className="text-muted">
          {error.kind === "unreachable"
            ? `Can't reach the API at ${API_URL}.`
            : `The API answered with ${error.status}: ${error.message}`}
        </span>
      </p>
      <div className="mt-2">
        <RetryButton />
      </div>
    </div>
  );
}

export function EmptyState({
  title,
  children,
  action,
}: {
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="max-w-md px-4 py-12">
      <h2 className="font-semibold">{title}</h2>
      {children && <p className="mt-1 text-muted">{children}</p>}
      {action && <div className="mt-4 flex gap-2">{action}</div>}
    </div>
  );
}

export function ClearFiltersLink({ href }: { href: string }) {
  return (
    <Link href={href} className="btn">
      Clear filters
    </Link>
  );
}

export function JobRowsSkeleton({ rows = 6 }: { rows?: number }) {
  return (
    <div aria-hidden>
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="flex gap-4 border-b border-line px-4 py-3">
          <div className="w-14 shrink-0">
            <div className="skeleton mx-auto h-10 w-10 rounded-full" />
            <div className="skeleton mx-auto mt-1.5 h-3 w-10" />
          </div>
          <div className="flex-1 space-y-2 pt-1">
            <div className="skeleton h-4 w-2/3" />
            <div className="skeleton h-3 w-1/3" />
            <div className="skeleton h-3 w-1/4" />
          </div>
          <div className="skeleton hidden h-8 w-28 sm:block" />
        </div>
      ))}
    </div>
  );
}

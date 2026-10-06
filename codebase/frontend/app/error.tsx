"use client";

export default function Error({ reset }: { error: Error; reset: () => void }) {
  return (
    <div className="p-4 pt-6">
      <div role="alert" className="max-w-xl border border-line-strong bg-surface p-5">
        <h2 className="font-semibold">This page failed to render</h2>
        <p className="mt-1 text-muted">Something unexpected happened. The details are in the frontend server log.</p>
        <button type="button" className="btn mt-4" onClick={reset}>
          Try again
        </button>
      </div>
    </div>
  );
}

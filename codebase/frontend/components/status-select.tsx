"use client";

import { useState } from "react";
import { api } from "@/lib/api/client";
import { detailMessage } from "@/lib/api/errors";
import type { ApplicationStatus } from "@/lib/api/types";
import { STATUSES } from "@/lib/job-query";
import { cap } from "@/lib/format";
import { useApp } from "./providers";

/** Optimistic: the new value shows at once and is put back if the backend refuses it. */
export function StatusSelect({
  jobId,
  initial,
  label,
}: {
  jobId: number;
  initial: ApplicationStatus;
  label: string;
}) {
  const { toast } = useApp();
  const [status, setStatus] = useState(initial);
  // Fresh data from the server (router.refresh, back navigation) replaces the local value.
  const [seen, setSeen] = useState(initial);
  if (initial !== seen) {
    setSeen(initial);
    setStatus(initial);
  }

  async function change(next: ApplicationStatus) {
    const previous = status;
    setStatus(next);
    try {
      const { response, error } = await api.PATCH("/jobs/{job_id}/application", {
        params: { path: { job_id: jobId } },
        body: { status: next },
      });
      if (!response.ok) throw new Error(detailMessage(error));
    } catch (e) {
      setStatus(previous);
      toast({
        kind: "error",
        title: "Status not saved",
        detail: [e instanceof TypeError ? "Could not reach the backend." : (e as Error).message],
      });
    }
  }

  return (
    <select
      aria-label={`Status for ${label}`}
      value={status}
      onChange={(e) => change(e.target.value as ApplicationStatus)}
      className="field h-7 w-32 text-[13px]"
    >
      {STATUSES.map((s) => (
        <option key={s} value={s}>
          {cap(s)}
        </option>
      ))}
    </select>
  );
}

"use client";

import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";
import { Loader2, RefreshCw } from "lucide-react";
import { api } from "@/lib/api/client";
import { detailMessage } from "@/lib/api/errors";
import { useApp } from "./providers";

/** Scores every unscored or out-of-date job (not just this one), then reloads the page's data. */
export function RescoreButton({ className = "" }: { className?: string }) {
  const router = useRouter();
  const { toast } = useApp();
  const [running, setRunning] = useState(false);
  const [reloading, startReload] = useTransition();
  const busy = running || reloading;

  async function run() {
    setRunning(true);
    try {
      const { data, error } = await api.POST("/scores/recompute");
      if (!data) {
        toast({ kind: "error", title: "Not rescored", detail: [detailMessage(error)] });
        return;
      }
      if (data.scoring) toast({ kind: "warning", title: "Rescore", detail: [data.scoring] });
      else toast({ kind: "success", title: "Scores are up to date" });
      startReload(() => router.refresh());
    } catch {
      toast({ kind: "error", title: "Not rescored", detail: ["Could not reach the backend."] });
    } finally {
      setRunning(false);
    }
  }

  return (
    <button
      type="button"
      className={`btn ${className}`}
      onClick={run}
      disabled={busy}
      title="Score new jobs and recompute scores made from an older resume, config or listing"
    >
      {busy ? <Loader2 size={14} className="spin" aria-hidden /> : <RefreshCw size={14} aria-hidden />}
      {busy ? "Rescoring…" : "Rescore"}
    </button>
  );
}

"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { api } from "@/lib/api/client";
import { detailMessage } from "@/lib/api/errors";
import type { Dashboard } from "@/lib/api/types";
import { Dialog } from "./dialog";

export function DeleteDashboardDialog({
  dashboard,
  open,
  onClose,
}: {
  dashboard: Dashboard;
  open: boolean;
  onClose: () => void;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function confirm() {
    setBusy(true);
    setError(null);
    try {
      const { response, error: err } = await api.DELETE("/dashboards/{dashboard_id}", {
        params: { path: { dashboard_id: dashboard.id } },
      });
      if (!response.ok) return setError(detailMessage(err));
      onClose();
      router.push("/");
      router.refresh();
    } catch {
      setError("Could not reach the backend.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onClose={onClose} title={`Delete "${dashboard.name}"?`}>
      <p className="mt-2 text-muted">
        The dashboard and its saved view are removed. Its {dashboard.total_jobs} jobs stay in the
        database and in All jobs, with their status and notes.
      </p>
      {error && (
        <p role="alert" className="mt-3 text-[13px] text-danger">
          {error}
        </p>
      )}
      <div className="mt-5 flex justify-end gap-2">
        <button type="button" className="btn" onClick={onClose} autoFocus>
          Cancel
        </button>
        <button type="button" className="btn btn-danger" onClick={confirm} disabled={busy}>
          {busy ? "Deleting…" : "Delete dashboard"}
        </button>
      </div>
    </Dialog>
  );
}

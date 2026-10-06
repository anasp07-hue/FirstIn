"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Loader2, Pencil, RefreshCw } from "lucide-react";
import { api } from "@/lib/api/client";
import type { Dashboard } from "@/lib/api/types";
import { DashboardFormDialog } from "./dashboard-form";
import { useApp } from "./providers";

export function RefreshButton({
  dashboard,
  primary = false,
}: {
  dashboard: Dashboard;
  primary?: boolean;
}) {
  const { refresh, refreshingId } = useApp();
  const running = refreshingId === dashboard.id;
  const busyElsewhere = refreshingId !== null && !running;
  return (
    <button
      type="button"
      className={`btn ${primary ? "btn-primary" : ""}`}
      disabled={refreshingId !== null}
      title={busyElsewhere ? "Another dashboard is refreshing" : "Search every source for this dashboard's keywords"}
      onClick={() => refresh(dashboard)}
    >
      {running ? <Loader2 size={14} className="spin" aria-hidden /> : <RefreshCw size={14} aria-hidden />}
      {running ? "Refreshing…" : "Refresh"}
    </button>
  );
}

export function DashboardActions({ dashboard }: { dashboard: Dashboard }) {
  const [editing, setEditing] = useState(false);
  return (
    <div className="flex gap-2">
      <button type="button" className="btn" onClick={() => setEditing(true)}>
        <Pencil size={14} aria-hidden /> Edit
      </button>
      <RefreshButton dashboard={dashboard} />
      <DashboardFormDialog open={editing} onClose={() => setEditing(false)} dashboard={dashboard} />
    </div>
  );
}

/**
 * Opening a dashboard counts as viewing it: this resets its "new" count in the sidebar. New jobs that
 * arrive while it is open (a refresh) are being viewed too, so they are marked again.
 */
export function MarkViewed({ id, hadNew }: { id: number; hadNew: boolean }) {
  const router = useRouter();
  const done = useRef<number | null>(null);
  useEffect(() => {
    if (done.current === id && !hadNew) return;
    done.current = id;
    api
      .POST("/dashboards/{dashboard_id}/viewed", { params: { path: { dashboard_id: id } } })
      .then(({ data }) => {
        if (data && hadNew) router.refresh();
      })
      .catch(() => {}); // the count is cosmetic; a failure here is not worth interrupting for
  }, [id, hadNew, router]);
  return null;
}

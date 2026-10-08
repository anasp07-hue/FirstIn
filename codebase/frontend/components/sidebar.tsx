"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { BarChart3, Loader2, Menu, Plus, Trash2, X } from "lucide-react";
import type { Dashboard } from "@/lib/api/types";
import { DashboardFormDialog } from "./dashboard-form";
import { DeleteDashboardDialog } from "./delete-dashboard";
import { useApp } from "./providers";
import { RescoreButton } from "./rescore-button";

/** The dashboard switcher. Below `md` it becomes a drawer behind a top bar. */
export function Sidebar({
  dashboards,
  loadError,
  allJobs,
}: {
  dashboards: Dashboard[];
  loadError: boolean;
  allJobs: number | null;
}) {
  const pathname = usePathname();
  const { refreshingId } = useApp();
  const [drawer, setDrawer] = useState(false);
  const [creating, setCreating] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const match = /^\/d\/(\d+)/.exec(pathname);
  const activeId = match ? Number(match[1]) : null;
  const active = dashboards.find((d) => d.id === activeId);

  const linkBase =
    "group relative flex min-h-9 items-center gap-2 border-l-2 px-3 py-1.5 hover:bg-sunken";
  const state = (on: boolean) =>
    on ? "border-accent bg-sunken font-medium" : "border-transparent";

  return (
    <>
      <div className="flex h-12 items-center justify-between border-b border-line px-4 md:hidden">
        <span className="font-semibold">auto-job</span>
        <button
          type="button"
          className="btn"
          onClick={() => setDrawer(true)}
          aria-expanded={drawer}
          aria-controls="sidebar"
        >
          <Menu size={16} aria-hidden /> Dashboards
        </button>
      </div>
      {drawer && (
        <div
          className="fixed inset-0 z-20 bg-black/40 md:hidden"
          onClick={() => setDrawer(false)}
          aria-hidden
        />
      )}
      <aside
        id="sidebar"
        aria-label="Dashboards"
        className={`fixed inset-y-0 left-0 z-30 flex w-72 flex-col border-r border-line bg-surface transition-transform duration-150 md:sticky md:top-0 md:h-screen md:w-64 md:translate-x-0 md:transition-none ${
          // `invisible` also takes the closed drawer's links out of the tab order on small screens.
          drawer ? "translate-x-0" : "invisible -translate-x-full md:visible"
        }`}
        onClick={(e) => {
          if ((e.target as HTMLElement).closest("a")) setDrawer(false);
        }}
      >
        <div className="flex items-center justify-between gap-2 p-3">
          <button
            type="button"
            className="btn btn-primary h-9 flex-1"
            onClick={() => setCreating(true)}
          >
            <Plus size={16} aria-hidden /> Create dashboard
          </button>
          <button
            type="button"
            className="btn btn-quiet px-2 md:hidden"
            aria-label="Close menu"
            onClick={() => setDrawer(false)}
          >
            <X size={16} aria-hidden />
          </button>
        </div>

        <nav aria-label="Dashboards" className="min-h-0 flex-1 overflow-y-auto pb-2">
          <Link
            href="/"
            aria-current={pathname === "/" ? "page" : undefined}
            className={`${linkBase} ${state(pathname === "/")}`}
          >
            <span className="flex-1">All jobs</span>
            {allJobs !== null && <span className="text-xs text-muted">{allJobs}</span>}
          </Link>
          <p className="mt-3 mb-1 px-3 text-xs font-medium text-muted">Dashboards</p>
          {loadError ? (
            <p className="px-3 py-2 text-[13px] text-danger">Could not load dashboards.</p>
          ) : dashboards.length === 0 ? (
            <p className="px-3 py-2 text-[13px] text-muted">
              None yet. A dashboard is a saved keyword search.
            </p>
          ) : (
            <ul>
              {dashboards.map((d) => (
                <li key={d.id}>
                  <Link
                    href={`/d/${d.id}`}
                    aria-current={d.id === activeId ? "page" : undefined}
                    className={`${linkBase} ${state(d.id === activeId)}`}
                  >
                    <span className="min-w-0 flex-1">
                      <span className="block truncate" title={d.name}>
                        {d.name}
                      </span>
                      <span className="block truncate text-xs font-normal text-muted" title={d.keywords.join(", ")}>
                        {d.keywords.join(", ")}
                      </span>
                    </span>
                    {refreshingId === d.id && (
                      <Loader2 size={14} className="spin text-muted" aria-label="Refreshing" />
                    )}
                    {d.new_jobs > 0 && (
                      <span
                        className="rounded-sm bg-accent-soft px-1.5 text-xs font-medium text-accent"
                        title={`${d.new_jobs} added since you last opened it`}
                      >
                        {d.new_jobs} new
                      </span>
                    )}
                    <span className="w-7 text-right text-xs text-muted" title={`${d.open_jobs} open jobs`}>
                      {d.open_jobs}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </nav>

        <div className="space-y-1 border-t border-line p-3">
          <Link
            href="/stats"
            aria-current={pathname === "/stats" ? "page" : undefined}
            className={`flex h-8 items-center gap-2 rounded-sm px-2 hover:bg-sunken ${
              pathname === "/stats" ? "bg-sunken font-medium" : "text-muted"
            }`}
          >
            <BarChart3 size={16} aria-hidden /> Stats
          </Link>
          <RescoreButton className="w-full" />
          <button
            type="button"
            className="btn btn-danger w-full"
            disabled={!active}
            title={active ? undefined : "Open a dashboard to delete it"}
            onClick={() => setDeleting(true)}
          >
            <Trash2 size={14} aria-hidden /> Delete dashboard
          </button>
        </div>
      </aside>

      <DashboardFormDialog open={creating} onClose={() => setCreating(false)} />
      {active && (
        <DeleteDashboardDialog
          dashboard={active}
          open={deleting}
          onClose={() => setDeleting(false)}
        />
      )}
    </>
  );
}

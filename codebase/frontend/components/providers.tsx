"use client";

import { useRouter } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { AlertTriangle, CheckCircle2, Info, X } from "lucide-react";
import { api } from "@/lib/api/client";
import { detailMessage } from "@/lib/api/errors";
import type { Dashboard, RefreshResult } from "@/lib/api/types";

type ToastKind = "success" | "warning" | "error";
type Toast = { id: number; kind: ToastKind; title: string; detail?: string[] };

type Ctx = {
  toast: (t: Omit<Toast, "id">) => void;
  refreshingId: number | null;
  refresh: (dashboard: Pick<Dashboard, "id" | "name">) => Promise<void>;
};

const AppContext = createContext<Ctx | null>(null);

export function useApp(): Ctx {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("useApp must be used inside <Providers>");
  return ctx;
}

const ICONS = { success: CheckCircle2, warning: AlertTriangle, error: AlertTriangle };
const TONES = { success: "text-high", warning: "text-medium", error: "text-danger" };

/** Toasts (a quiet corner log) and the refresh action, shared by the sidebar and the page header
 *  so both show the same running state. */
export function Providers({ children }: { children: ReactNode }) {
  const router = useRouter();
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [refreshingId, setRefreshingId] = useState<number | null>(null);
  const nextId = useRef(1);

  const dismiss = useCallback((id: number) => setToasts((all) => all.filter((t) => t.id !== id)), []);

  const toast = useCallback(
    (t: Omit<Toast, "id">) => {
      const id = nextId.current++;
      setToasts((all) => [...all.slice(-3), { ...t, id }]);
      if (t.kind === "success") setTimeout(() => dismiss(id), 6000);
    },
    [dismiss],
  );

  const refresh = useCallback(
    async (dashboard: Pick<Dashboard, "id" | "name">) => {
      setRefreshingId(dashboard.id);
      try {
        const { data, error, response } = await api.POST("/dashboards/{dashboard_id}/refresh", {
          params: { path: { dashboard_id: dashboard.id } },
        });
        if (data) {
          toast(refreshToast(dashboard.name, data));
          router.refresh();
        } else if (response.status === 409) {
          toast({
            kind: "warning",
            title: "Another refresh is already running",
            detail: ["The backend runs one refresh at a time. Try again when it finishes."],
          });
        } else {
          toast({ kind: "error", title: `Refresh failed`, detail: [detailMessage(error)] });
        }
      } catch {
        toast({
          kind: "error",
          title: "Refresh failed",
          detail: ["Could not reach the backend. It may have stopped."],
        });
      } finally {
        setRefreshingId(null);
      }
    },
    [router, toast],
  );

  const value = useMemo(() => ({ toast, refreshingId, refresh }), [toast, refreshingId, refresh]);

  return (
    <AppContext.Provider value={value}>
      {children}
      <div
        role="status"
        aria-live="polite"
        className="pointer-events-none fixed right-4 bottom-4 z-50 flex w-80 max-w-[calc(100%-32px)] flex-col gap-2"
      >
        {toasts.map((t) => {
          const Icon = ICONS[t.kind] ?? Info;
          return (
            <div
              key={t.id}
              className="pointer-events-auto rounded-sm border border-line-strong bg-surface p-3 text-[13px]"
            >
              <div className="flex items-start gap-2">
                <Icon size={16} aria-hidden className={`mt-0.5 shrink-0 ${TONES[t.kind]}`} />
                <p className="min-w-0 flex-1 font-medium">{t.title}</p>
                <button
                  type="button"
                  onClick={() => dismiss(t.id)}
                  aria-label="Dismiss notification"
                  className="text-muted hover:text-ink"
                >
                  <X size={14} aria-hidden />
                </button>
              </div>
              {t.detail && t.detail.length > 0 && (
                <ul className="mt-1.5 max-h-40 space-y-0.5 overflow-auto pl-6 text-muted">
                  {t.detail.map((d, i) => (
                    <li key={i} className="break-words">
                      {d}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          );
        })}
      </div>
    </AppContext.Provider>
  );
}

function refreshToast(name: string, r: RefreshResult): Omit<Toast, "id"> {
  const sum = (key: "new" | "updated" | "closed") => r.boards.reduce((n, b) => n + b[key], 0);
  const detail = r.boards
    .filter((b) => b.error)
    .map((b) => `${b.source}/${b.board}: ${b.error}`);
  // One line per source and reason, not per board ("simplify: ..." once for both of its lists).
  const notRun = new Map<string, string[]>();
  for (const b of r.boards) {
    if (!b.not_run_reason) continue;
    const key = `${b.source}: ${b.not_run_reason}`;
    notRun.set(key, [...(notRun.get(key) ?? []), b.board]);
  }
  for (const [reason, boards] of notRun) {
    detail.push(`Not run${boards.length > 1 ? ` (${boards.length} boards)` : ""}: ${reason}`);
  }
  // A search that stopped partway kept what it found, but the next refresh covers it again.
  const stopped = r.boards.filter((b) => b.incomplete_reason);
  for (const b of stopped) detail.push(`Stopped early, ${b.source}/${b.board}: ${b.incomplete_reason}`);
  if (r.scoring) detail.push(`Scoring skipped: ${r.scoring}`);
  const failed = r.boards_failed > 0;
  const ran = r.boards.length - r.boards_not_run;
  return {
    kind: failed || stopped.length > 0 || r.scoring ? "warning" : "success",
    title:
      `${name}: ${sum("new")} new, ${sum("updated")} updated, ${sum("closed")} closed` +
      (failed ? `; ${r.boards_failed} of ${ran} boards failed` : "") +
      (stopped.length > 0 ? `; ${stopped.length} stopped early` : "") +
      (r.boards_not_run > 0 ? `; ${r.boards_not_run} not run` : ""),
    detail,
  };
}

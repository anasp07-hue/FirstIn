"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { api } from "@/lib/api/client";
import { detailMessage } from "@/lib/api/errors";
import type { Dashboard } from "@/lib/api/types";
import { Dialog } from "./dialog";

/** "a, b,, A" -> ["a", "b"]: blanks and repeats are dropped, as the backend does too. */
function parseKeywords(text: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const part of text.split(",")) {
    const word = part.trim();
    if (word && !seen.has(word.toLowerCase())) {
      seen.add(word.toLowerCase());
      out.push(word);
    }
  }
  return out;
}

/** Create (no `dashboard`) or edit a dashboard. */
export function DashboardFormDialog({
  open,
  onClose,
  dashboard,
}: {
  open: boolean;
  onClose: () => void;
  dashboard?: Dashboard;
}) {
  return (
    <Dialog open={open} onClose={onClose} title={dashboard ? "Edit dashboard" : "New dashboard"}>
      <Form dashboard={dashboard} onClose={onClose} />
    </Dialog>
  );
}

function Form({ dashboard, onClose }: { dashboard?: Dashboard; onClose: () => void }) {
  const router = useRouter();
  const [name, setName] = useState(dashboard?.name ?? "");
  const [keywords, setKeywords] = useState(dashboard?.keywords.join(", ") ?? "");
  const [similar, setSimilar] = useState(dashboard?.include_similar ?? true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const list = parseKeywords(keywords);
    if (!name.trim()) return setError("Give the dashboard a name.");
    if (list.length === 0) return setError("Enter at least one keyword.");
    if (list.length > 20) return setError("Use at most 20 keywords.");
    setBusy(true);
    setError(null);
    try {
      const body = { name: name.trim(), keywords: list, include_similar: similar };
      const res = dashboard
        ? await api.PATCH("/dashboards/{dashboard_id}", {
            params: { path: { dashboard_id: dashboard.id } },
            body,
          })
        : await api.POST("/dashboards", {
            body: { ...body, filters: { priority: [], source: [], status: [] } },
          });
      if (!res.data) {
        setError(detailMessage(res.error));
        return;
      }
      onClose();
      if (!dashboard) router.push(`/d/${res.data.id}`);
      router.refresh();
    } catch {
      setError("Could not reach the backend.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="mt-4 space-y-4" noValidate>
      <div>
        <label htmlFor="d-name" className="label">
          Name
        </label>
        <input
          id="d-name"
          className="field w-full"
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={100}
          autoFocus
          placeholder="Data internships"
        />
      </div>
      <div>
        <label htmlFor="d-keywords" className="label">
          Keywords, separated by commas
        </label>
        <textarea
          id="d-keywords"
          className="field w-full"
          rows={2}
          value={keywords}
          onChange={(e) => setKeywords(e.target.value)}
          placeholder="software engineer, data engineer"
          aria-describedby="d-keywords-help"
        />
        <p id="d-keywords-help" className="mt-1 text-xs text-muted">
          A job matches if its title contains any of them.
        </p>
      </div>
      <label className="flex items-start gap-2">
        <input
          type="checkbox"
          checked={similar}
          onChange={(e) => setSimilar(e.target.checked)}
          className="mt-1 h-4 w-4 accent-[var(--accent)]"
        />
        <span>
          <span className="font-medium">Include similar listings</span>
          <span className="block text-xs text-muted">
            Also match close synonyms of each keyword. Off means exact keywords only.
          </span>
        </span>
      </label>
      {error && (
        <p role="alert" className="text-[13px] text-danger">
          {error}
        </p>
      )}
      <div className="flex justify-end gap-2 pt-1">
        <button type="button" className="btn" onClick={onClose}>
          Cancel
        </button>
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? "Saving…" : dashboard ? "Save changes" : "Create dashboard"}
        </button>
      </div>
    </form>
  );
}

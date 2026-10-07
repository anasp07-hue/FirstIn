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

/** As the backend compares keywords: spaces collapsed, case ignored. */
function normalize(keyword: string): string {
  return keyword.trim().split(/\s+/).join(" ").toLowerCase();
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
  // Suggested titles the user crossed out, per keyword; saved with the form.
  const [removed, setRemoved] = useState<Record<string, string[]>>({});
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
      // Only removals the user could see: the list is hidden while the toggle is off.
      const kept = new Set(list.map(normalize));
      const shown = similar ? (dashboard?.similar_titles ?? {}) : {};
      for (const [keyword, titles] of Object.entries(shown)) {
        const cut = removed[keyword] ?? [];
        if (cut.length === 0 || !kept.has(normalize(keyword))) continue;
        const put = await api.PUT("/similar-titles", {
          body: { keyword, titles: titles.filter((t) => !cut.includes(t)) },
        });
        if (put.error) {
          setError(detailMessage(put.error));
          return;
        }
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
            Also match close synonyms of each keyword and related titles suggested by the local
            model. Off means exact keywords only.
          </span>
        </span>
      </label>
      {similar && (
        <SimilarTitles
          suggestions={dashboard?.similar_titles ?? {}}
          removed={removed}
          onToggle={(keyword, title) =>
            setRemoved((prev) => {
              const cut = prev[keyword] ?? [];
              return {
                ...prev,
                [keyword]: cut.includes(title) ? cut.filter((t) => t !== title) : [...cut, title],
              };
            })
          }
        />
      )}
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

/** The model's related titles per keyword, each removable (and restorable until saved). */
function SimilarTitles({
  suggestions,
  removed,
  onToggle,
}: {
  suggestions: Record<string, string[]>;
  removed: Record<string, string[]>;
  onToggle: (keyword: string, title: string) => void;
}) {
  const entries = Object.entries(suggestions).filter(([, titles]) => titles.length > 0);
  if (entries.length === 0) {
    return (
      <p className="text-xs text-muted">
        Related titles are suggested on the next refresh. You can remove any that don&apos;t fit
        here afterwards.
      </p>
    );
  }
  return (
    <fieldset className="space-y-2 rounded-sm border border-line px-3 py-2">
      <legend className="px-1 text-xs font-medium">Also searching</legend>
      {entries.map(([keyword, titles]) => (
        <div key={keyword}>
          <p className="text-xs text-muted">For &ldquo;{keyword}&rdquo;</p>
          <ul className="mt-1 flex flex-wrap gap-1.5">
            {titles.map((title) => {
              const off = (removed[keyword] ?? []).includes(title);
              return (
                <li key={title}>
                  <button
                    type="button"
                    onClick={() => onToggle(keyword, title)}
                    aria-pressed={!off}
                    aria-label={off ? `Restore ${title}` : `Remove ${title}`}
                    className={`inline-flex h-6 items-center gap-1 rounded-sm border px-1.5 text-xs ${
                      off
                        ? "border-line text-muted line-through"
                        : "border-line-strong bg-sunken hover:border-danger"
                    }`}
                  >
                    {title}
                    <span aria-hidden="true">{off ? "↺" : "×"}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
      <p className="text-xs text-muted">
        Removing a title applies to every dashboard with that keyword.
      </p>
    </fieldset>
  );
}

"use client";

import { useState } from "react";
import { api } from "@/lib/api/client";
import { detailMessage } from "@/lib/api/errors";
import { useApp } from "./providers";

export function NotesEditor({ jobId, initial }: { jobId: number; initial: string }) {
  const { toast } = useApp();
  const [saved, setSaved] = useState(initial);
  const [text, setText] = useState(initial);
  const [busy, setBusy] = useState(false);

  async function save() {
    setBusy(true);
    try {
      const { response, error } = await api.PATCH("/jobs/{job_id}/application", {
        params: { path: { job_id: jobId } },
        body: { notes: text },
      });
      if (!response.ok) throw new Error(detailMessage(error));
      setSaved(text);
    } catch (e) {
      toast({
        kind: "error",
        title: "Notes not saved",
        detail: [e instanceof TypeError ? "Could not reach the backend." : (e as Error).message],
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <label htmlFor="notes" className="label">
        Notes
      </label>
      <textarea
        id="notes"
        className="field w-full"
        rows={5}
        maxLength={20000}
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="Contacts, deadlines, what to mention"
      />
      <div className="mt-2 flex items-center gap-3">
        <button type="button" className="btn" onClick={save} disabled={busy || text === saved}>
          {busy ? "Saving…" : "Save notes"}
        </button>
        {text === saved && saved !== "" && <span className="text-xs text-muted">Saved</span>}
      </div>
    </div>
  );
}

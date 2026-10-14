"use client";

import { useState } from "react";
import { Loader2 } from "lucide-react";
import { api } from "@/lib/api/client";
import { detailMessage } from "@/lib/api/errors";
import type { ExplainOut } from "@/lib/api/types";

type State =
  | { kind: "idle" }
  | { kind: "busy" }
  | { kind: "done"; result: ExplainOut }
  | { kind: "error"; message: string };

/**
 * "Explain more" (spec FR-13c): one call to the local model, 10-30 s. Nothing is saved, so the result
 * lives here until the page is left. The text comes from a model that read an untrusted job posting,
 * so it is only ever rendered as React text: no HTML, no markdown, no links.
 */
export function ExplainMore({ jobId }: { jobId: number }) {
  const [state, setState] = useState<State>({ kind: "idle" });
  const busy = state.kind === "busy";

  async function run() {
    setState({ kind: "busy" });
    try {
      const { data, error, response } = await api.POST("/jobs/{job_id}/tailoring-guide/explain", {
        params: { path: { job_id: jobId } },
      });
      if (data) setState({ kind: "done", result: data });
      else if (response.status === 409)
        setState({
          kind: "error",
          message:
            "The local model is busy with something else (another explanation or a tailoring, maybe in another tab). Try again when it finishes.",
        });
      else setState({ kind: "error", message: detailMessage(error) });
    } catch {
      setState({ kind: "error", message: "Could not reach the backend. It may have stopped." });
    }
  }

  return (
    <section aria-labelledby="explain-h" className="border-t border-line pt-4">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <div className="min-w-0">
          <h3 id="explain-h" className="text-[13px] font-medium">
            Suggestions from the local model
          </h3>
          <p className="text-xs text-muted">
            Reads the listing and this guide, then writes a few specific suggestions. Nothing is saved.
          </p>
        </div>
        <button type="button" className="btn" onClick={run} disabled={busy}>
          {busy && <Loader2 size={14} className="spin" aria-hidden />}
          {busy ? "Writing suggestions… (10–30 s)" : state.kind === "done" ? "Write again" : "Explain more"}
        </button>
      </div>

      <div aria-live="polite" className="mt-3 empty:mt-0">
        {state.kind === "error" && (
          <p role="alert" className="max-w-xl border border-line-strong bg-surface px-3 py-2.5 text-[13px]">
            <span className="font-medium">Suggestions not written.</span>{" "}
            <span className="text-muted">{state.message}</span>
          </p>
        )}
        {state.kind === "done" && <Suggestions result={state.result} />}
      </div>
    </section>
  );
}

function Suggestions({ result }: { result: ExplainOut }) {
  const { suggestions, dropped, model } = result;
  return (
    <div className="space-y-2">
      {suggestions.length === 0 ? (
        <p className="text-muted">The model had nothing to add beyond the guide above.</p>
      ) : (
        <ol className="divide-y divide-line border-y border-line">
          {suggestions.map((s, i) => (
            <li key={i} className="grid grid-cols-[1.25rem_minmax(0,1fr)] gap-x-2 py-2.5">
              <span className="text-muted" aria-hidden>
                {i + 1}
              </span>
              <div className="min-w-0 space-y-2">
                <p className="break-words">{s.text}</p>
                {s.refers_to.map((r) => (
                  <figure key={r.ref} className="border-l-2 border-line-strong pl-3">
                    <blockquote className="text-[13px] break-words">{r.text}</blockquote>
                    <figcaption className="text-xs text-muted">{r.label}</figcaption>
                  </figure>
                ))}
              </div>
            </li>
          ))}
        </ol>
      )}
      {dropped > 0 && (
        <p className="text-xs text-muted">
          {dropped === 1 ? "1 suggestion was" : `${dropped} suggestions were`} removed by the checks:
          naming a skill your resume doesn&apos;t show, containing a link, or running too long.
        </p>
      )}
      <p className="text-xs text-muted">Written by {model}. Check each one against your resume.</p>
    </div>
  );
}

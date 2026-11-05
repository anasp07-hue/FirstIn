"use client";

import { useRouter } from "next/navigation";
import { useRef, useState, type FormEvent, type ReactNode } from "react";
import { Plus } from "lucide-react";
import { api } from "@/lib/api/client";
import { detailMessage } from "@/lib/api/errors";
import { Dialog } from "./dialog";
import { useApp } from "./providers";

type DashboardChoice = { id: number; name: string };
type Field = "url" | "title" | "company" | "description";

/**
 * Manual add (spec FR-4a): a job found anywhere else, by pasting its URL and text. Nothing is
 * fetched from the URL; the pasted text is what's stored and scored.
 */
export function AddJobButton({
  dashboards,
  dashboardId,
}: {
  dashboards: DashboardChoice[];
  dashboardId: number | null;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="btn" onClick={() => setOpen(true)}>
        <Plus size={14} aria-hidden /> Add job
      </button>
      <Dialog open={open} onClose={() => setOpen(false)} title="Add a job" wide>
        <AddJobForm
          dashboards={dashboards}
          dashboardId={dashboardId}
          onClose={() => setOpen(false)}
        />
      </Dialog>
    </>
  );
}

/** What's wrong with each required field, before anything is sent. */
function check(values: Record<Field, string>): Partial<Record<Field, string>> {
  const errors: Partial<Record<Field, string>> = {};
  if (!/^https?:\/\/\S+$/i.test(values.url.trim()))
    errors.url = "The address has to start with http:// or https://";
  if (!values.title.trim()) errors.title = "Enter the job title.";
  if (!values.company.trim()) errors.company = "Enter the company.";
  if (!values.description.trim()) errors.description = "Paste the listing's description.";
  return errors;
}

function AddJobForm({
  dashboards,
  dashboardId,
  onClose,
}: {
  dashboards: DashboardChoice[];
  dashboardId: number | null;
  onClose: () => void;
}) {
  const router = useRouter();
  const { toast } = useApp();
  const [values, setValues] = useState<Record<Field, string>>({
    url: "",
    title: "",
    company: "",
    description: "",
  });
  const [location, setLocation] = useState("");
  const [remote, setRemote] = useState<"" | "yes" | "no">("");
  const [target, setTarget] = useState(dashboardId === null ? "" : String(dashboardId));
  const [errors, setErrors] = useState<Partial<Record<Field, string>>>({});
  const [failure, setFailure] = useState<string | null>(null); // from the API or the network
  const [busy, setBusy] = useState(false);
  const formRef = useRef<HTMLFormElement>(null);

  const set = (field: Field) => (value: string) => {
    setValues((prev) => ({ ...prev, [field]: value }));
    if (errors[field]) setErrors((prev) => ({ ...prev, [field]: undefined }));
  };

  async function submit(e: FormEvent) {
    e.preventDefault();
    const found = check(values);
    setErrors(found);
    setFailure(null);
    const first = (["url", "title", "company", "description"] as const).find((f) => found[f]);
    if (first) {
      formRef.current?.querySelector<HTMLElement>(`#j-${first}`)?.focus();
      return;
    }
    setBusy(true);
    try {
      const { data, error } = await api.POST("/jobs/import", {
        body: {
          url: values.url.trim(),
          title: values.title.trim(),
          company: values.company.trim(),
          description: values.description,
          location: location.trim() || null,
          remote: remote === "" ? null : remote === "yes",
          dashboard_id: target === "" ? null : Number(target),
        },
      });
      if (!data) {
        setFailure(detailMessage(error));
        return;
      }
      const job = data.job;
      const scoring = data.scoring ? [`Not scored yet: ${data.scoring}`] : [];
      toast(
        !data.created
          ? {
              kind: "success",
              title: "That listing was already saved",
              detail: ["Opening the job you have; the pasted text wasn't stored again."],
            }
          : data.attached
            ? {
                kind: "success",
                title: `You already had ${job.title} at ${job.company}`,
                detail: [
                  "It came from another source, so its description from there is kept. Your link was added to it.",
                  ...scoring,
                ],
              }
            : {
                kind: data.scoring ? "warning" : "success",
                title: `Added ${job.title} at ${job.company}`,
                detail: scoring.length > 0 ? scoring : undefined,
              },
      );
      onClose();
      router.push(`/jobs/${job.id}`);
      router.refresh();
    } catch {
      setFailure("Could not reach the backend.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form ref={formRef} onSubmit={submit} className="mt-1 space-y-4" noValidate>
      <p className="text-[13px] text-muted">
        For a listing you found somewhere else. Nothing is fetched from the address: what you paste
        here is what&apos;s saved and scored.
      </p>
      <TextField
        id="j-url"
        label="Listing address"
        error={errors.url}
        input={(props) => (
          <input
            {...props}
            type="url"
            inputMode="url"
            value={values.url}
            onChange={(e) => set("url")(e.target.value)}
            maxLength={2048}
            autoFocus
            placeholder="https://careers.example.com/jobs/123"
          />
        )}
      />
      <div className="grid gap-4 sm:grid-cols-2">
        <TextField
          id="j-title"
          label="Job title"
          error={errors.title}
          input={(props) => (
            <input
              {...props}
              value={values.title}
              onChange={(e) => set("title")(e.target.value)}
              maxLength={500}
            />
          )}
        />
        <TextField
          id="j-company"
          label="Company"
          error={errors.company}
          input={(props) => (
            <input
              {...props}
              value={values.company}
              onChange={(e) => set("company")(e.target.value)}
              maxLength={500}
            />
          )}
        />
        <div>
          <label htmlFor="j-location" className="label">
            Location <span className="font-normal">(optional)</span>
          </label>
          <input
            id="j-location"
            className="field w-full"
            value={location}
            onChange={(e) => setLocation(e.target.value)}
            maxLength={500}
            placeholder="Chicago, IL"
          />
        </div>
        <div>
          <label htmlFor="j-remote" className="label">
            Remote <span className="font-normal">(optional)</span>
          </label>
          <select
            id="j-remote"
            className="field w-full"
            value={remote}
            onChange={(e) => setRemote(e.target.value as "" | "yes" | "no")}
          >
            <option value="">The listing doesn&apos;t say</option>
            <option value="yes">Yes</option>
            <option value="no">No</option>
          </select>
        </div>
        <div>
          <label htmlFor="j-dashboard" className="label">
            Add to dashboard
          </label>
          <select
            id="j-dashboard"
            className="field w-full"
            value={target}
            onChange={(e) => setTarget(e.target.value)}
          >
            <option value="">None (All jobs only)</option>
            {dashboards.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </select>
        </div>
      </div>
      <TextField
        id="j-description"
        label="Description"
        error={errors.description}
        help="The more of the listing you paste, the better the match score and tailoring guide."
        input={(props) => (
          <textarea
            {...props}
            className={`${props.className} h-36 resize-y font-[inherit] sm:h-56`}
            value={values.description}
            onChange={(e) => set("description")(e.target.value)}
            maxLength={50_000}
            placeholder="Paste the whole listing: responsibilities, requirements, location, pay."
          />
        )}
      />
      {failure && (
        <p role="alert" className="text-[13px] text-danger">
          {failure}
        </p>
      )}
      <div className="flex justify-end gap-2 pt-1">
        <button type="button" className="btn" onClick={onClose} disabled={busy}>
          Cancel
        </button>
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? "Adding…" : "Add job"}
        </button>
      </div>
    </form>
  );
}

type InputProps = {
  id: string;
  className: string;
  required: true;
  "aria-invalid": boolean;
  "aria-describedby": string | undefined;
};

/** A required field with its label, an optional hint and its own error message under it. */
function TextField({
  id,
  label,
  error,
  help,
  input,
}: {
  id: string;
  label: string;
  error?: string;
  help?: string;
  input: (props: InputProps) => ReactNode;
}) {
  const described = [error && `${id}-error`, help && `${id}-help`].filter(Boolean).join(" ");
  return (
    <div>
      <label htmlFor={id} className="label">
        {label}
      </label>
      {input({
        id,
        className: `field w-full ${error ? "border-danger" : ""}`,
        required: true,
        "aria-invalid": Boolean(error),
        "aria-describedby": described || undefined,
      })}
      {error && (
        <p id={`${id}-error`} className="mt-1 text-xs text-danger">
          {error}
        </p>
      )}
      {help && (
        <p id={`${id}-help`} className="mt-1 text-xs text-muted">
          {help}
        </p>
      )}
    </div>
  );
}

"use client";

import { ChevronDown } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";

/** A button that opens a small checkbox list. Closes on Escape or a click outside. */
export function MultiSelect({
  label,
  options,
  selected,
  onChange,
}: {
  label: string;
  options: { value: string; label: string }[];
  selected: string[];
  onChange: (next: string[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const panelId = useId();

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);

  return (
    <div
      ref={root}
      className="relative"
      onKeyDown={(e) => {
        if (e.key === "Escape" && open) {
          e.stopPropagation();
          setOpen(false);
        }
      }}
    >
      <button
        type="button"
        className="btn"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen(!open)}
      >
        {label}
        {selected.length > 0 && (
          <span className="rounded-sm bg-accent-soft px-1.5 text-xs text-accent">
            {selected.length}
          </span>
        )}
        <ChevronDown size={14} aria-hidden />
      </button>
      {open && (
        <div
          id={panelId}
          role="group"
          aria-label={label}
          className="absolute left-0 z-20 mt-1 max-h-72 min-w-44 overflow-auto rounded-sm border border-line-strong bg-surface p-1"
        >
          {options.length === 0 && <p className="px-2 py-1.5 text-muted">No options yet</p>}
          {options.map((o) => (
            <label key={o.value} className="flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 hover:bg-sunken">
              <input
                type="checkbox"
                className="h-4 w-4 accent-[var(--accent)]"
                checked={selected.includes(o.value)}
                onChange={(e) =>
                  onChange(
                    e.target.checked ? [...selected, o.value] : selected.filter((v) => v !== o.value),
                  )
                }
              />
              {o.label}
            </label>
          ))}
        </div>
      )}
    </div>
  );
}

"use client";

import type { ReactNode } from "react";

/** Up/Down arrows move between the job links, so a long list can be scanned from the keyboard. */
export function KeyNav({ children }: { children: ReactNode }) {
  return (
    <ul
      onKeyDown={(e) => {
        if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
        const target = e.target as HTMLElement;
        if (!target.matches("[data-row-link]")) return;
        const links = Array.from(e.currentTarget.querySelectorAll<HTMLElement>("[data-row-link]"));
        const next = links[links.indexOf(target) + (e.key === "ArrowDown" ? 1 : -1)];
        if (next) {
          e.preventDefault();
          next.focus();
        }
      }}
    >
      {children}
    </ul>
  );
}

import type { components } from "./schema";

export type ApiError =
  | { kind: "unreachable" }
  | { kind: "http"; status: number; message: string };

export type Result<T> = { ok: true; data: T } | { ok: false; error: ApiError };

/** FastAPI sends `{detail: "text"}` or, for 422, `{detail: [{loc, msg}, ...]}`. */
export function detailMessage(body: unknown, fallback = "Something went wrong."): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      const items = detail as components["schemas"]["ValidationError"][];
      return items
        .map((d) => {
          const field = d.loc.filter((p) => p !== "body" && p !== "query").join(".");
          return field ? `${field}: ${d.msg}` : d.msg;
        })
        .join("; ");
    }
  }
  return fallback;
}

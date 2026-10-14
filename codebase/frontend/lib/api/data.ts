import { cache } from "react";
import { api } from "./client";
import type { paths } from "./schema";
import { detailMessage, type Result } from "./errors";
import type {
  Dashboard,
  JobDetail,
  JobPage,
  Stats,
  TailoredResume,
  TailoredResumeSummary,
  TailoringGuideOut,
} from "./types";

type Query = NonNullable<paths["/jobs"]["get"]["parameters"]["query"]>;

/** Turns a fetch into a Result so pages can render an error state instead of throwing. */
async function wrap<T>(
  run: () => Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<Result<T>> {
  try {
    const { data, error, response } = await run();
    if (data !== undefined) return { ok: true, data };
    return {
      ok: false,
      error: { kind: "http", status: response.status, message: detailMessage(error) },
    };
  } catch {
    return { ok: false, error: { kind: "unreachable" } };
  }
}

// React's cache() shares one result between the layout and the page within a single request.
export const getDashboards = cache(
  (): Promise<Result<Dashboard[]>> => wrap(() => api.GET("/dashboards")),
);

export const getStats = cache((): Promise<Result<Stats>> => wrap(() => api.GET("/stats")));

export function getJobs(query: Query): Promise<Result<JobPage>> {
  return wrap(() => api.GET("/jobs", { params: { query } }));
}

// Cached too: the job page's metadata and body both need it.
export const getJob = cache(
  (id: number): Promise<Result<JobDetail>> =>
    wrap(() => api.GET("/jobs/{job_id}", { params: { path: { job_id: id } } })),
);

// Built by the backend on each request from the listing and the current master resume (no LLM).
export const getTailoringGuide = cache(
  (id: number): Promise<Result<TailoringGuideOut>> =>
    wrap(() => api.GET("/jobs/{job_id}/tailoring-guide", { params: { path: { job_id: id } } })),
);

// Every saved tailored resume for a job, newest first (summaries only).
export function getTailoredResumes(jobId: number): Promise<Result<TailoredResumeSummary[]>> {
  return wrap(() => api.GET("/jobs/{job_id}/resumes", { params: { path: { job_id: jobId } } }));
}

// One version in full: what changed, the ATS check and its files.
export function getTailoredResume(id: number): Promise<Result<TailoredResume>> {
  return wrap(() => api.GET("/resumes/{resume_id}", { params: { path: { resume_id: id } } }));
}

export type JobsQuery = Query;

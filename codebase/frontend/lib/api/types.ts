// Aliases of the generated schema (npm run gen:api). Nothing here is hand-written data shape.
import type { components } from "./schema";

type S = components["schemas"];

export type Dashboard = S["DashboardOut"];
export type DashboardFilters = S["DashboardFilters"];
export type JobSummary = S["JobSummary"];
export type JobPage = S["JobPage"];
export type JobDetail = S["JobDetail"];
export type Stats = S["StatsOut"];
export type Priority = S["Priority"];
export type RefreshResult = S["RefreshOut"];
export type ApplicationStatus = S["ApplicationOut"]["status"];
export type Check = S["Check"];
export type TailoringGuideOut = S["TailoringGuideOut"];
export type TailoringGuide = S["TailoringGuide"];
export type ExplainOut = S["ExplainOut"];
export type TailorOut = S["TailorOut"];
export type TailoredResume = S["TailoredResumeOut"];
export type TailoredResumeSummary = S["TailoredResumeSummary"];
export type Change = S["Change"];
export type AtsReport = S["AtsReport"];

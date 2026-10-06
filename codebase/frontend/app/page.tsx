import { JobsView } from "@/components/jobs-view";
import { parseFilters } from "@/lib/job-query";

export const metadata = { title: "All jobs" };

export default async function AllJobsPage({ searchParams }: PageProps<"/">) {
  const filters = parseFilters(await searchParams);
  return <JobsView basePath="/" dashboard={null} filters={filters} />;
}

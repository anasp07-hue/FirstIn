import type { Metadata } from "next";
import { Providers } from "@/components/providers";
import { Sidebar } from "@/components/sidebar";
import { getDashboards, getStats } from "@/lib/api/data";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "auto-job", template: "%s | auto-job" },
  description: "Job listings from your keyword searches, scored against your resume.",
};

// Every page shows live data from the local API, so nothing is prerendered at build time.
export const dynamic = "force-dynamic";

export default async function RootLayout({ children }: LayoutProps<"/">) {
  // Layout and page both ask for the dashboards; the data layer shares one request between them.
  const [dashboards, stats] = await Promise.all([getDashboards(), getStats()]);
  return (
    <html lang="en" className="h-full">
      <body className="min-h-full">
        <Providers>
          <a
            href="#main"
            className="sr-only z-50 rounded-sm bg-surface px-3 py-2 focus:not-sr-only focus:fixed focus:top-2 focus:left-2"
          >
            Skip to content
          </a>
          <div className="flex min-h-screen flex-col md:flex-row">
            <Sidebar
              dashboards={dashboards.ok ? dashboards.data : []}
              loadError={!dashboards.ok}
              allJobs={stats.ok ? stats.data.open_jobs : null}
            />
            <main id="main" className="min-w-0 flex-1">
              {children}
            </main>
          </div>
        </Providers>
      </body>
    </html>
  );
}

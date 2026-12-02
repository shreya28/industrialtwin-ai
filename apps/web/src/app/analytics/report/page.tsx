import type { Metadata } from "next";
import { Suspense } from "react";

import { ReportView } from "@/components/analytics/report-view";

export const metadata: Metadata = { title: "Analytics report" };

/** Printable report: light "paper" layout on screen and in print. */
export default function AnalyticsReportPage() {
  return (
    <div className="min-h-screen bg-white text-zinc-900 [color-scheme:light]">
      <Suspense fallback={<p className="p-8 text-sm text-zinc-500">Preparing report…</p>}>
        <ReportView />
      </Suspense>
    </div>
  );
}

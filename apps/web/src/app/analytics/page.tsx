import type { Metadata } from "next";
import { BarChart3 } from "lucide-react";
import { Suspense } from "react";

import { AnalyticsView } from "@/components/analytics/analytics-view";
import { AppShell } from "@/components/layout/app-shell";

export const metadata: Metadata = { title: "Analytics" };

export default function AnalyticsPage() {
  return (
    <AppShell
      activeHref="/analytics"
      title="Analytics: energy, operations and recommendations"
      icon={<BarChart3 className="size-4 text-accent" aria-hidden />}
    >
      <Suspense fallback={<p className="py-10 text-center text-xs text-muted-foreground">Loading…</p>}>
        <AnalyticsView />
      </Suspense>
    </AppShell>
  );
}

import type { Metadata } from "next";
import { ScanSearch } from "lucide-react";

import { AnomalyView } from "@/components/anomalies/anomaly-view";
import { AppShell } from "@/components/layout/app-shell";

export const metadata: Metadata = { title: "Anomaly Intelligence" };

export default function AnomaliesPage() {
  return (
    <AppShell
      activeHref="/anomalies"
      title="Anomaly Intelligence"
      icon={<ScanSearch className="size-4 text-accent" aria-hidden />}
    >
      <AnomalyView />
    </AppShell>
  );
}

import type { Metadata } from "next";
import { Activity } from "lucide-react";

import { AppShell } from "@/components/layout/app-shell";
import { MonitoringView } from "@/components/telemetry/monitoring-view";

export const metadata: Metadata = { title: "Monitoring" };

export default function MonitoringPage() {
  return (
    <AppShell
      activeHref="/monitoring"
      title="Monitoring"
      icon={<Activity className="size-4 text-accent" aria-hidden />}
    >
      <MonitoringView />
    </AppShell>
  );
}

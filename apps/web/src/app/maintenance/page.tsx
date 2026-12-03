import type { Metadata } from "next";
import { Wrench } from "lucide-react";

import { AppShell } from "@/components/layout/app-shell";
import { MaintenanceView } from "@/components/operations/maintenance-view";

export const metadata: Metadata = { title: "Maintenance" };

export default function MaintenancePage() {
  return (
    <AppShell
      activeHref="/maintenance"
      title="Predictive maintenance"
      icon={<Wrench className="size-4 text-accent" aria-hidden />}
    >
      <MaintenanceView />
    </AppShell>
  );
}

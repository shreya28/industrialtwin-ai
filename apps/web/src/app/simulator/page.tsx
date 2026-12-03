import type { Metadata } from "next";
import { SlidersHorizontal } from "lucide-react";

import { RequirePermission } from "@/components/auth/access";
import { AppShell } from "@/components/layout/app-shell";
import { SimulatorPanel } from "@/components/simulator/simulator-panel";

export const metadata: Metadata = { title: "Simulator" };

export default function SimulatorPage() {
  return (
    <AppShell
      activeHref="/simulator"
      title="Simulator"
      icon={<SlidersHorizontal className="size-4 text-accent" aria-hidden />}
    >
      <RequirePermission permission="platform.control">
        <SimulatorPanel />
      </RequirePermission>
    </AppShell>
  );
}

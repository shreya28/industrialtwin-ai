import type { Metadata } from "next";
import { FlaskConical } from "lucide-react";
import { Suspense } from "react";

import { AppShell } from "@/components/layout/app-shell";
import { SimulationLab } from "@/components/simulation/simulation-lab";

export const metadata: Metadata = { title: "Simulation Lab" };

// The machine and tab come from the URL (useSearchParams), which Next requires inside
// <Suspense>; the shell around it is static.
export default function SimulationPage() {
  return (
    <AppShell
      activeHref="/simulation"
      title="Simulation Lab"
      icon={<FlaskConical className="size-4 text-accent" aria-hidden />}
    >
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading…</p>}>
        <SimulationLab />
      </Suspense>
    </AppShell>
  );
}

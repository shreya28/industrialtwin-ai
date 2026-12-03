import type { Metadata } from "next";
import { Siren } from "lucide-react";
import { Suspense } from "react";

import { AppShell } from "@/components/layout/app-shell";
import { IncidentView } from "@/components/operations/incident-view";

export const metadata: Metadata = { title: "Incident" };

export default function IncidentPage() {
  return (
    <AppShell
      activeHref="/operations"
      title="Incident"
      icon={<Siren className="size-4 text-accent" aria-hidden />}
    >
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading incident…</p>}>
        <IncidentView />
      </Suspense>
    </AppShell>
  );
}

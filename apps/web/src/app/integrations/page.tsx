import type { Metadata } from "next";
import { Cable } from "lucide-react";
import { Suspense } from "react";

import { IntegrationsView } from "@/components/integrations/integrations-view";
import { AppShell } from "@/components/layout/app-shell";

export const metadata: Metadata = { title: "Integrations" };

export default function IntegrationsPage() {
  return (
    <AppShell
      activeHref="/integrations"
      title="Integrations: connectors, API keys, webhooks and data exchange"
      icon={<Cable className="size-4 text-accent" aria-hidden />}
    >
      <Suspense fallback={<p className="py-10 text-center text-xs text-muted-foreground">Loading…</p>}>
        <IntegrationsView />
      </Suspense>
    </AppShell>
  );
}

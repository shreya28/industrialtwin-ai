import type { Metadata } from "next";
import { Siren } from "lucide-react";
import { Suspense } from "react";

import { AppShell } from "@/components/layout/app-shell";
import { OperationsView } from "@/components/operations/operations-view";

export const metadata: Metadata = { title: "Operations" };

// The tab comes from the URL (useSearchParams), which Next requires inside <Suspense>.
export default function OperationsPage() {
  return (
    <AppShell
      activeHref="/operations"
      title="Operations: alerts & incidents"
      icon={<Siren className="size-4 text-accent" aria-hidden />}
    >
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading operations…</p>}>
        <OperationsView />
      </Suspense>
    </AppShell>
  );
}

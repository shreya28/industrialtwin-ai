import type { Metadata } from "next";
import { Wrench } from "lucide-react";
import { Suspense } from "react";

import { AppShell } from "@/components/layout/app-shell";
import { WorkOrderView } from "@/components/operations/work-order-view";

export const metadata: Metadata = { title: "Work order" };

export default function WorkOrderPage() {
  return (
    <AppShell
      activeHref="/maintenance"
      title="Work order"
      icon={<Wrench className="size-4 text-accent" aria-hidden />}
    >
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading work order…</p>}>
        <WorkOrderView />
      </Suspense>
    </AppShell>
  );
}

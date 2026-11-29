import type { Metadata } from "next";
import { Activity } from "lucide-react";
import { Suspense } from "react";

import { AppShell } from "@/components/layout/app-shell";
import { MachinePageView } from "@/components/machine/machine-page-view";

export const metadata: Metadata = { title: "Machine" };

// The id is read on the client (useParams), which Next requires inside <Suspense>;
// the shell around it is static.
export default function MachinePage() {
  return (
    <AppShell
      activeHref="/twin"
      title="Machine"
      icon={<Activity className="size-4 text-accent" aria-hidden />}
    >
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading machine…</p>}>
        <MachinePageView />
      </Suspense>
    </AppShell>
  );
}

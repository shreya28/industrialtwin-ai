import type { Metadata } from "next";
import { Factory } from "lucide-react";

import { FleetView } from "@/components/fleet/fleet-view";
import { AppShell } from "@/components/layout/app-shell";

export const metadata: Metadata = { title: "Fleet" };

export default function FleetPage() {
  return (
    <AppShell
      activeHref="/fleet"
      title="Fleet: all sites"
      icon={<Factory className="size-4 text-accent" aria-hidden />}
    >
      <FleetView />
    </AppShell>
  );
}

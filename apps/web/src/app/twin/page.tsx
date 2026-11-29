import type { Metadata } from "next";
import { Boxes } from "lucide-react";

import { AppShell } from "@/components/layout/app-shell";
import { TwinView } from "@/components/twin/twin-view";

export const metadata: Metadata = { title: "Digital twin" };

export default function TwinPage() {
  return (
    <AppShell
      activeHref="/twin"
      title="Digital twin"
      icon={<Boxes className="size-4 text-accent" aria-hidden />}
    >
      <TwinView />
    </AppShell>
  );
}

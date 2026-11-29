import type { Metadata } from "next";
import { BrainCircuit } from "lucide-react";

import { AppShell } from "@/components/layout/app-shell";
import { InsightsView } from "@/components/predictions/insights-view";

export const metadata: Metadata = { title: "AI Insights" };

export default function InsightsPage() {
  return (
    <AppShell
      activeHref="/insights"
      title="AI Insights"
      icon={<BrainCircuit className="size-4 text-accent" aria-hidden />}
    >
      <InsightsView />
    </AppShell>
  );
}

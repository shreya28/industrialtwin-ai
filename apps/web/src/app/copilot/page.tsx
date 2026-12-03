import type { Metadata } from "next";
import { Bot } from "lucide-react";
import { Suspense } from "react";

import { CopilotView } from "@/components/copilot/copilot-view";
import { AppShell } from "@/components/layout/app-shell";

export const metadata: Metadata = { title: "Copilot" };

export default function CopilotPage() {
  return (
    <AppShell
      activeHref="/copilot"
      title="Copilot: questions about your machines and sites"
      icon={<Bot className="size-4 text-accent" aria-hidden />}
    >
      <Suspense fallback={<p className="py-10 text-center text-xs text-muted-foreground">Loading…</p>}>
        <CopilotView />
      </Suspense>
    </AppShell>
  );
}

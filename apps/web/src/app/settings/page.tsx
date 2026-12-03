import type { Metadata } from "next";
import { Settings } from "lucide-react";
import { Suspense } from "react";

import { AppShell } from "@/components/layout/app-shell";
import { SettingsView } from "@/components/settings/settings-view";

export const metadata: Metadata = { title: "Settings" };

// The tab comes from the URL (useSearchParams), which Next requires inside <Suspense>.
export default function SettingsPage() {
  return (
    <AppShell
      activeHref="/settings"
      title="Settings: organization, sites and team"
      icon={<Settings className="size-4 text-accent" aria-hidden />}
    >
      <Suspense
        fallback={
          <p className="text-sm text-muted-foreground">Loading settings…</p>
        }
      >
        <SettingsView />
      </Suspense>
    </AppShell>
  );
}

"use client";

import { ShieldAlert } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";

import { useAuth } from "@/components/auth/auth-provider";
import { ApiKeysPanel } from "@/components/integrations/api-keys-panel";
import { ConnectorsPanel } from "@/components/integrations/connectors-panel";
import { CsvPanel } from "@/components/integrations/csv-panel";
import { HealthPanel } from "@/components/integrations/health-panel";
import { WebhooksPanel } from "@/components/integrations/webhooks-panel";
import { cn } from "@/lib/utils";

type Tab = "health" | "connectors" | "api-keys" | "webhooks" | "csv";

const TABS: { id: Tab; label: string; manageOnly: boolean }[] = [
  { id: "health", label: "Health", manageOnly: false },
  { id: "connectors", label: "Connectors", manageOnly: false },
  { id: "api-keys", label: "API keys", manageOnly: true },
  { id: "webhooks", label: "Webhooks", manageOnly: true },
  { id: "csv", label: "Import & export", manageOnly: false },
];

export function IntegrationsView() {
  const router = useRouter();
  const params = useSearchParams();
  const { me, can } = useAuth();
  const canManage = can("integrations.manage");
  const canView = canManage || can("integrations.view");
  const canImport = me?.sites.some((s) => can("machines.configure", s.id)) ?? false;

  if (!me) return null;
  if (!canView) {
    return (
      <div className="mx-auto max-w-md rounded-lg border border-border bg-card/60 p-6 text-center text-sm">
        <ShieldAlert className="mx-auto mb-2 size-6 text-muted-foreground" aria-hidden />
        <p className="font-medium">Integrations are managed by organization admins</p>
        <p className="mt-1 text-xs text-muted-foreground">
          Site managers can see their sites&apos; integration status. Ask an organization admin if you need access.
        </p>
      </div>
    );
  }

  const tabs = TABS.filter((t) => canManage || !t.manageOnly);
  const requested = params.get("tab");
  const tab: Tab = tabs.some((t) => t.id === requested) ? (requested as Tab) : "health";
  const selected = params.get("id");
  const go = (next: Tab, id?: string | null) => {
    const q = new URLSearchParams({ tab: next });
    if (id) q.set("id", id);
    router.replace(`/integrations?${q}`, { scroll: false });
  };

  return (
    <div className="space-y-5">
      <div role="tablist" aria-label="Integrations" className="flex gap-1 overflow-x-auto border-b border-border">
        {tabs.map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            aria-selected={tab === t.id}
            className={cn(
              "-mb-px shrink-0 border-b-2 px-3 py-2 text-sm",
              tab === t.id
                ? "border-primary text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
            onClick={() => go(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>
      <div role="tabpanel">
        {tab === "health" && <HealthPanel onOpen={(id) => go("connectors", id)} />}
        {tab === "connectors" && (
          <ConnectorsPanel selected={selected} onSelect={(id) => go("connectors", id)} canManage={canManage} />
        )}
        {tab === "api-keys" && <ApiKeysPanel />}
        {tab === "webhooks" && <WebhooksPanel />}
        {tab === "csv" && <CsvPanel canImport={canImport} />}
      </div>
    </div>
  );
}

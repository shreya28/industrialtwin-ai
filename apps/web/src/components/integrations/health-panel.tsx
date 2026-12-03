"use client";

import { RefreshCw } from "lucide-react";
import { useEffect } from "react";

import { ErrorNote } from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import {
  IntegrationStatusChip,
  Section,
  SimulatedTag,
  Stat,
  useLoad,
} from "@/components/integrations/common";
import {
  ago,
  counterLabel,
  integrationsApi,
  KIND_LABEL,
  orderedCounters,
} from "@/lib/integrations";

/** Status, last sync, errors and ingestion volume for every integration the caller may see. */
export function HealthPanel({ onOpen }: { onOpen: (id: string) => void }) {
  const { data, error, reload } = useLoad((s) => integrationsApi.health(s));

  useEffect(() => {
    const t = window.setInterval(reload, 15_000);
    return () => window.clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
        <span>Refreshes every 15 s{data && ` · updated ${ago(data.generated_at)}`}</span>
        <Button size="xs" variant="outline" className="ml-auto" onClick={reload}>
          <RefreshCw aria-hidden /> Refresh
        </Button>
      </div>
      <ErrorNote error={error} />
      {data && data.integrations_running === false && (
        <p className="rounded-md border border-warning/50 bg-warning/10 px-3 py-2 text-xs">
          Integrations are switched off in this deployment (INTEGRATIONS_ENABLED=false). Settings can
          be edited, but no connector runs and no webhook is sent.
        </p>
      )}

      {data && data.needs_attention.length > 0 && (
        <Section title="Needs attention" description="Enabled integrations that are failing or rejecting data.">
          <ul className="space-y-2 text-xs">
            {data.needs_attention.map((n) => (
              <li key={n.id} className="flex flex-wrap items-center gap-2">
                <IntegrationStatusChip status={n.status} />
                <button type="button" className="font-medium underline-offset-2 hover:underline" onClick={() => onOpen(n.id)}>
                  {n.name}
                </button>
                <span className="text-muted-foreground">{n.detail ?? "No detail recorded"}</span>
              </li>
            ))}
          </ul>
        </Section>
      )}

      {data && (
        <Section
          title="Connectors and sources"
          description="Volume counts since the connector last started; last sync is the last successful read or delivery."
        >
          {data.integrations.length === 0 ? (
            <p className="text-xs text-muted-foreground">No integrations configured yet.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[760px] text-left text-xs">
                <thead className="text-[11px] text-muted-foreground">
                  <tr>
                    <th className="py-1.5 pr-3 font-medium">Integration</th>
                    <th className="py-1.5 pr-3 font-medium">Status</th>
                    <th className="py-1.5 pr-3 font-medium">Last sync</th>
                    <th className="py-1.5 pr-3 font-medium">Volume</th>
                    <th className="py-1.5 font-medium">Last error</th>
                  </tr>
                </thead>
                <tbody>
                  {data.integrations.map((i) => (
                    <tr key={i.id} className="border-t border-border align-top">
                      <td className="py-2 pr-3">
                        <button type="button" className="font-medium underline-offset-2 hover:underline" onClick={() => onOpen(i.id)}>
                          {i.name}
                        </button>
                        <span className="block text-[11px] text-muted-foreground">
                          {KIND_LABEL[i.kind]} · {i.site_code ?? "no site"}
                        </span>
                        {i.simulated && <SimulatedTag />}
                      </td>
                      <td className="py-2 pr-3">
                        <IntegrationStatusChip status={i.status} />
                        {i.status_detail && (
                          <span className="mt-1 block max-w-[16rem] text-[11px] text-muted-foreground">{i.status_detail}</span>
                        )}
                      </td>
                      <td className="py-2 pr-3 whitespace-nowrap">{ago(i.last_success_at)}</td>
                      <td className="py-2 pr-3">
                        <dl className="grid grid-cols-[auto_auto] gap-x-2 font-mono text-[11px]">
                          {orderedCounters(i.counters)
                            .slice(0, 6)
                            .map(([k, v]) => (
                              <div key={k} className="contents">
                                <dt className="text-muted-foreground">{counterLabel(k)}</dt>
                                <dd className="tabular-nums">{v ?? "—"}</dd>
                              </div>
                            ))}
                        </dl>
                      </td>
                      <td className="py-2 text-[11px]">
                        {i.last_error ? (
                          <>
                            <span className="block max-w-[18rem] text-destructive">{i.last_error}</span>
                            <span className="text-muted-foreground">{ago(i.last_error_at)}</span>
                          </>
                        ) : (
                          <span className="text-muted-foreground">none</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Section>
      )}

      <div className="grid gap-4 lg:grid-cols-3">
        {data?.builtin_mqtt && (
          <Section title="Built-in MQTT ingest" description="The deployment's own broker path (platform operators only).">
            <p className="mb-2 text-xs">
              {data.builtin_mqtt.enabled
                ? data.builtin_mqtt.connected
                  ? "Connected"
                  : `Not connected${data.builtin_mqtt.last_error ? `: ${data.builtin_mqtt.last_error}` : ""}`
                : "Disabled"}
            </p>
            <div className="grid grid-cols-2 gap-2">
              <Stat label="Received" value={String(data.builtin_mqtt.counters.received ?? 0)} />
              <Stat label="Stored" value={String(data.builtin_mqtt.counters.stored ?? 0)} />
              <Stat label="Queue depth" value={data.builtin_mqtt.queue_depth} />
              <Stat label="Write failures" value={data.builtin_mqtt.dropped_write_failed} />
            </div>
          </Section>
        )}
        {data?.webhooks && (
          <Section title="Webhooks" description={`Delivery job last ran ${ago(data.webhooks.job_last_run_at)}.`}>
            {!data.webhooks.available && (
              <p className="mb-2 text-[11px] text-warning">
                INTEGRATIONS_SECRET_KEY is not set: webhooks cannot be signed, so none are sent.
              </p>
            )}
            <div className="grid grid-cols-2 gap-2">
              <Stat label="Endpoints enabled" value={`${data.webhooks.enabled}/${data.webhooks.endpoints}`} />
              <Stat label="Delivered (24 h)" value={data.webhooks.delivered_24h} />
              <Stat label="Pending" value={data.webhooks.pending} />
              <Stat label="Failed" value={data.webhooks.failed} />
            </div>
          </Section>
        )}
        {data?.api_keys && (
          <Section title="Public API" description="Requests made with this organization's API keys.">
            <div className="grid grid-cols-2 gap-2">
              <Stat label="Active keys" value={`${data.api_keys.active}/${data.api_keys.total}`} />
              <Stat label="Requests (1 h)" value={data.api_keys.requests_1h} />
              <Stat label="Rate-limited (1 h)" value={data.api_keys.rate_limited_1h} />
              <Stat label="Server errors (1 h)" value={data.api_keys.server_errors_1h} />
            </div>
          </Section>
        )}
      </div>
    </div>
  );
}

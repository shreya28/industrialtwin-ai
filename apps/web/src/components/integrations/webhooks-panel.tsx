"use client";

import { KeyRound, Plus, Power, RotateCcw, Send, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { ErrorNote, Field, Input, useAction } from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import { fmtTime, OneTimeSecret, Section, useLoad } from "@/components/integrations/common";
import { ago, integrationsApi, type Webhook, type WebhookCreated } from "@/lib/integrations";
import { cn } from "@/lib/utils";

function CreateWebhookForm({ onCreated }: { onCreated: (w: WebhookCreated) => void }) {
  const { me } = useAuth();
  const catalog = useLoad((s) => integrationsApi.catalog(s));
  const [name, setName] = useState("");
  const [url, setUrl] = useState("https://");
  const [events, setEvents] = useState<string[]>(["alert.critical"]);
  const [allSites, setAllSites] = useState(true);
  const [siteIds, setSiteIds] = useState<string[]>([]);
  const action = useAction();
  const toggle = (list: string[], v: string) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const created = await action.run(() =>
      integrationsApi.webhooks.create({
        name,
        url,
        events,
        site_ids: allSites ? null : siteIds,
        enabled: true,
      }),
    );
    if (created) onCreated(created);
  };

  return (
    <form className="space-y-3 text-xs" onSubmit={submit}>
      {catalog.data && !catalog.data.webhooks_available && (
        <p className="text-warning">
          INTEGRATIONS_SECRET_KEY is not set on the API server, so webhooks cannot be signed or sent.
        </p>
      )}
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Name">
          <Input value={name} onChange={(e) => setName(e.target.value)} required maxLength={120} />
        </Field>
        <Field label="Endpoint URL (HTTPS, public address)">
          <Input type="url" value={url} onChange={(e) => setUrl(e.target.value)} required maxLength={500} />
        </Field>
      </div>
      <fieldset>
        <legend className="mb-1 font-medium">Events</legend>
        {catalog.data?.webhook_events.map((ev) => (
          <label key={ev.event} className="flex items-start gap-2">
            <input
              type="checkbox"
              className="mt-0.5"
              checked={events.includes(ev.event)}
              onChange={() => setEvents((v) => toggle(v, ev.event))}
            />
            <span>
              <code className="font-mono">{ev.event}</code>
              <span className="block text-[11px] text-muted-foreground">{ev.description}</span>
            </span>
          </label>
        ))}
      </fieldset>
      <fieldset>
        <legend className="mb-1 font-medium">Sites</legend>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={allSites} onChange={(e) => setAllSites(e.target.checked)} />
          Every site
        </label>
        {!allSites && (
          <div className="mt-1 grid gap-1 sm:grid-cols-2">
            {me?.sites.map((s) => (
              <label key={s.id} className="flex items-center gap-2">
                <input type="checkbox" checked={siteIds.includes(s.id)} onChange={() => setSiteIds((v) => toggle(v, s.id))} />
                {s.code} · {s.name}
              </label>
            ))}
          </div>
        )}
      </fieldset>
      <ErrorNote error={action.error} />
      <Button
        type="submit"
        size="sm"
        disabled={action.busy || !name || events.length === 0 || (!allSites && siteIds.length === 0)}
      >
        Create webhook
      </Button>
    </form>
  );
}

function Deliveries({ endpoint, version }: { endpoint: Webhook; version: number }) {
  const { data, error, reload } = useLoad((s) => integrationsApi.webhooks.deliveries(endpoint.id, s), [endpoint.id, version]);
  const action = useAction();
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2">
        <h3 className="text-xs font-semibold">Delivery log</h3>
        <Button size="xs" variant="ghost" className="ml-auto" onClick={reload}>
          Refresh
        </Button>
      </div>
      <ErrorNote error={error ?? action.error} />
      {data?.length === 0 && <p className="text-xs text-muted-foreground">No deliveries yet.</p>}
      {data && data.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] text-left text-[11px]">
            <thead className="text-muted-foreground">
              <tr>
                <th className="py-1 pr-2 font-medium">Created</th>
                <th className="py-1 pr-2 font-medium">Event</th>
                <th className="py-1 pr-2 font-medium">Status</th>
                <th className="py-1 pr-2 font-medium">Attempts</th>
                <th className="py-1 pr-2 font-medium">Last response</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {data.map((d) => (
                <tr key={d.id} className="border-t border-border/60 align-top">
                  <td className="py-1 pr-2 whitespace-nowrap">{fmtTime(d.created_at)}</td>
                  <td className="py-1 pr-2">
                    <code className="font-mono">{d.event_type}</code>
                    {d.is_test && <span className="ml-1 text-muted-foreground">(test)</span>}
                  </td>
                  <td
                    className={cn(
                      "py-1 pr-2",
                      d.status === "delivered" && "text-success",
                      d.status === "failed" && "text-destructive",
                    )}
                  >
                    {d.status}
                    {d.status === "pending" && d.next_attempt_at && (
                      <span className="block text-muted-foreground">next {fmtTime(d.next_attempt_at)}</span>
                    )}
                  </td>
                  <td className="py-1 pr-2">{d.attempts}</td>
                  <td className="py-1 pr-2">
                    {d.last_status_code ?? "—"}
                    {d.last_error && <span className="block max-w-[16rem] text-destructive">{d.last_error}</span>}
                  </td>
                  <td className="py-1">
                    {d.status === "failed" && endpoint.enabled && (
                      <Button
                        size="xs"
                        variant="outline"
                        disabled={action.busy}
                        onClick={async () => {
                          if (await action.run(() => integrationsApi.webhooks.retry(endpoint.id, d.id))) reload();
                        }}
                      >
                        Retry
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function WebhookDetail({ w, onChanged, onDeleted }: { w: Webhook; onChanged: () => void; onDeleted: () => void }) {
  const [secret, setSecret] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const [note, setNote] = useState<string | null>(null);
  const action = useAction();
  return (
    <div className="space-y-3 text-xs">
      <p className="break-all font-mono text-[11px]">{w.url}</p>
      <p className="text-muted-foreground">
        {w.events.join(", ")} · {w.site_ids ? `${w.site_ids.length} site(s)` : "all sites"} · secret v{w.secret_version}
        {" · "}last success {ago(w.last_success_at)} · {w.consecutive_failures} consecutive failures
      </p>
      {!w.enabled && w.disabled_reason && <p className="text-warning">Disabled: {w.disabled_reason}</p>}
      {secret && <OneTimeSecret label="Signing secret" value={secret} onDone={() => setSecret(null)} />}
      <div className="flex flex-wrap gap-2">
        <Button
          size="xs"
          variant="outline"
          disabled={action.busy || !w.enabled}
          onClick={async () => {
            if (await action.run(() => integrationsApi.webhooks.test(w.id))) {
              setNote("Test event queued; it appears in the log once sent.");
              setVersion((v) => v + 1);
            }
          }}
        >
          <Send aria-hidden /> Send test
        </Button>
        <Button
          size="xs"
          variant="outline"
          disabled={action.busy || !w.enabled || w.failed === 0}
          onClick={async () => {
            const r = await action.run(() => integrationsApi.webhooks.retry(w.id));
            if (r) {
              setNote(`${r.queued} failed deliveries queued again.`);
              setVersion((v) => v + 1);
              onChanged();
            }
          }}
        >
          <RotateCcw aria-hidden /> Retry failed ({w.failed})
        </Button>
        <Button
          size="xs"
          variant="outline"
          disabled={action.busy}
          onClick={async () => {
            if (await action.run(() => integrationsApi.webhooks.update(w.id, { enabled: !w.enabled }))) onChanged();
          }}
        >
          <Power aria-hidden /> {w.enabled ? "Disable" : "Enable"}
        </Button>
        <Button
          size="xs"
          variant="outline"
          disabled={action.busy}
          onClick={async () => {
            if (!window.confirm("Rotate the signing secret? The receiver must switch to the new secret.")) return;
            const r = await action.run(() => integrationsApi.webhooks.rotate(w.id));
            if (r) {
              setSecret(r.secret);
              onChanged();
            }
          }}
        >
          <KeyRound aria-hidden /> Rotate secret
        </Button>
        <Button
          size="xs"
          variant="destructive"
          disabled={action.busy}
          onClick={async () => {
            if (!window.confirm(`Delete webhook "${w.name}" and its delivery log?`)) return;
            if ((await action.run(() => integrationsApi.webhooks.remove(w.id))) !== undefined) onDeleted();
          }}
        >
          <Trash2 aria-hidden /> Delete
        </Button>
      </div>
      {note && <p className="text-muted-foreground">{note}</p>}
      <ErrorNote error={action.error} />
      <Deliveries endpoint={w} version={version} />
    </div>
  );
}

export function WebhooksPanel() {
  const list = useLoad((s) => integrationsApi.webhooks.list(s));
  const [selected, setSelected] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<WebhookCreated | null>(null);
  const current = list.data?.find((w) => w.id === selected) ?? null;

  return (
    <div className="grid gap-4 lg:grid-cols-[18rem_1fr]">
      <Section
        title="Webhooks"
        description="Signed POSTs to your systems. Retried with back-off; each event is sent once per endpoint."
        actions={
          <Button
            size="xs"
            onClick={() => {
              setCreating(true);
              setSelected(null);
            }}
          >
            <Plus aria-hidden /> New
          </Button>
        }
      >
        <ErrorNote error={list.error} />
        {list.data?.length === 0 && <p className="text-xs text-muted-foreground">No webhooks yet.</p>}
        <ul className="space-y-1">
          {list.data?.map((w) => (
            <li key={w.id}>
              <button
                type="button"
                onClick={() => {
                  setCreating(false);
                  setSelected(w.id);
                }}
                className={cn(
                  "w-full rounded-md px-2 py-1.5 text-left text-xs hover:bg-secondary/60",
                  w.id === selected && "bg-secondary",
                )}
              >
                <span className="block font-medium">{w.name}</span>
                <span className="text-[11px] text-muted-foreground">
                  {w.enabled ? "Enabled" : "Disabled"} · {w.delivered_24h} sent (24 h)
                  {w.failed > 0 && <span className="text-destructive"> · {w.failed} failed</span>}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </Section>
      <Section title={creating ? "New webhook" : (current?.name ?? "Select a webhook")}>
        {created && (
          <div className="mb-3">
            <OneTimeSecret label={`Signing secret for "${created.name}"`} value={created.secret} onDone={() => setCreated(null)} />
          </div>
        )}
        {creating ? (
          <CreateWebhookForm
            onCreated={(w) => {
              setCreated(w);
              setCreating(false);
              setSelected(w.id);
              list.reload();
            }}
          />
        ) : current ? (
          <WebhookDetail
            key={current.id}
            w={current}
            onChanged={list.reload}
            onDeleted={() => {
              setSelected(null);
              list.reload();
            }}
          />
        ) : (
          <p className="text-xs text-muted-foreground">
            Verify each request with the <code className="font-mono">X-ITW-Signature</code> header{" "}
            (<code className="font-mono">t=…,v1=…</code>): HMAC-SHA256 of <code className="font-mono">{"{t}.{raw body}"}</code> with
            your signing secret. <code className="font-mono">X-ITW-Delivery</code> stays the same across retries. See
            docs/INTEGRATIONS.md.
          </p>
        )}
      </Section>
    </div>
  );
}

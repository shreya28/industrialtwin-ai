"use client";

import { Pencil, Play, Plus, Power, RotateCcw, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { ErrorNote, Field, Input, Select, TextArea, useAction } from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import {
  fmtTime,
  IntegrationStatusChip,
  Section,
  SimulatedTag,
  useLoad,
} from "@/components/integrations/common";
import {
  ago,
  CONFIG_TEMPLATES,
  counterLabel,
  INTEGRATION_KINDS,
  integrationsApi,
  KIND_LABEL,
  orderedCounters,
  parseConfig,
  validSecretEnv,
  type Catalog,
  type Integration,
  type IntegrationKind,
  type ProbeResult,
} from "@/lib/integrations";
import { cn } from "@/lib/utils";

const SECRET_HELP: Record<IntegrationKind, string> = {
  mqtt: "Broker password (used with the configured username).",
  opcua: "Server password (used with the configured username).",
  simulated: "Not used.",
  weather: "Provider API key (OpenWeatherMap only; Open-Meteo needs none).",
};

function IntegrationForm({
  existing,
  catalog,
  onSaved,
  onCancel,
}: {
  existing: Integration | null;
  catalog: Catalog | null;
  onSaved: (i: Integration) => void;
  onCancel: () => void;
}) {
  const { me } = useAuth();
  const sites = (me?.sites ?? []).filter((s) => !s.archived);
  const [kind, setKind] = useState<IntegrationKind>(existing?.kind ?? "simulated");
  const [name, setName] = useState(existing?.name ?? "");
  const [siteId, setSiteId] = useState(existing?.site_id ?? sites[0]?.id ?? "");
  const [configText, setConfigText] = useState(
    JSON.stringify(existing?.config ?? CONFIG_TEMPLATES[existing?.kind ?? "simulated"], null, 2),
  );
  const [secretEnv, setSecretEnv] = useState(existing?.secret_env ?? "");
  const [enabled, setEnabled] = useState(existing?.enabled ?? false);
  const [localError, setLocalError] = useState<string | null>(null);
  const action = useAction();
  const secretInfo = catalog?.kinds.find((k) => k.kind === kind)?.secret;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setLocalError(null);
    const parsed = parseConfig(configText);
    if (!parsed.ok) return setLocalError(parsed.error);
    if (secretEnv && !validSecretEnv(secretEnv)) {
      return setLocalError("The secret variable must look like ITW_SECRET_NAME (capitals, digits, underscores).");
    }
    const saved = await action.run(() =>
      existing
        ? integrationsApi.update(existing.id, {
            name,
            site_id: siteId,
            config: parsed.value,
            secret_env: secretEnv || null,
            enabled,
          })
        : integrationsApi.create({
            kind,
            name,
            site_id: siteId,
            config: parsed.value,
            secret_env: secretEnv || null,
            enabled,
          }),
    );
    if (saved) onSaved(saved);
  };

  return (
    <form className="space-y-3" onSubmit={submit}>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Type">
          <Select
            value={kind}
            disabled={!!existing}
            onChange={(e) => {
              const k = e.target.value as IntegrationKind;
              setKind(k);
              setConfigText(JSON.stringify(CONFIG_TEMPLATES[k], null, 2));
            }}
          >
            {INTEGRATION_KINDS.map((k) => (
              <option key={k} value={k}>
                {KIND_LABEL[k]}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Name">
          <Input value={name} onChange={(e) => setName(e.target.value)} required maxLength={120} />
        </Field>
        <Field label="Site">
          <Select value={siteId} onChange={(e) => setSiteId(e.target.value)} required>
            {sites.map((s) => (
              <option key={s.id} value={s.id}>
                {s.code} · {s.name}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      {kind === "simulated" && (
        <p className="text-[11px] text-muted-foreground">
          Generates readings for the site&apos;s machines. They are stored with simulation ground truth, so they
          are always labelled simulated and never mistaken for real sensor data.
        </p>
      )}
      <Field label="Configuration (JSON)">
        <TextArea
          className="min-h-48 font-mono text-[11px]"
          value={configText}
          onChange={(e) => setConfigText(e.target.value)}
          spellCheck={false}
        />
      </Field>
      {secretInfo !== null && (
        <Field label="Secret environment variable (optional)">
          <Input
            value={secretEnv}
            placeholder="ITW_SECRET_PLANT_BROKER"
            onChange={(e) => setSecretEnv(e.target.value.toUpperCase())}
          />
          <span className="mt-1 block text-[11px] text-muted-foreground">
            {SECRET_HELP[kind]} Set the variable on the API server; only its name is stored here, never the value.
          </span>
        </Field>
      )}
      <label className="flex items-center gap-2 text-xs">
        <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
        Enabled (starts connecting within a few seconds of saving)
      </label>
      <ErrorNote error={localError ?? action.error} />
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={action.busy || !name || !siteId}>
          {existing ? "Save changes" : "Create integration"}
        </Button>
        <Button type="button" size="sm" variant="outline" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function IntegrationDetail({
  integration,
  canManage,
  catalog,
  onChanged,
  onDeleted,
}: {
  integration: Integration;
  canManage: boolean;
  catalog: Catalog | null;
  onChanged: () => void;
  onDeleted: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [probe, setProbe] = useState<ProbeResult | null>(null);
  const action = useAction();
  const events = useLoad((s) => integrationsApi.events(integration.id, s), [integration.id, integration.updated_at]);
  const i = integration;

  if (editing) {
    return (
      <IntegrationForm
        existing={i}
        catalog={catalog}
        onSaved={() => {
          setEditing(false);
          onChanged();
        }}
        onCancel={() => setEditing(false)}
      />
    );
  }

  return (
    <div className="space-y-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <IntegrationStatusChip status={i.status} />
        {i.simulated && <SimulatedTag />}
        <span className="text-muted-foreground">
          {KIND_LABEL[i.kind]} · site {i.site_code ?? "—"} · last sync {ago(i.last_success_at)}
        </span>
      </div>
      {i.status_detail && <p className="text-muted-foreground">{i.status_detail}</p>}
      {i.secret_env && (
        <p className={cn(i.secret_configured ? "text-muted-foreground" : "text-warning")}>
          Secret variable <code className="font-mono">{i.secret_env}</code>{" "}
          {i.secret_configured ? "is set on the server." : "is not set on the server; the connection will fail until it is."}
        </p>
      )}
      {canManage && (
        <div className="flex flex-wrap gap-2">
          <Button
            size="xs"
            variant="outline"
            disabled={action.busy}
            onClick={async () => {
              setProbe(null);
              const r = await action.run(() => integrationsApi.test(i.id));
              if (r) setProbe(r);
            }}
          >
            <Play aria-hidden /> Test connection
          </Button>
          <Button
            size="xs"
            variant="outline"
            disabled={action.busy || !i.enabled}
            title={i.enabled ? "Reconnect now, skipping the back-off wait" : "Enable it first"}
            onClick={async () => {
              if (await action.run(() => integrationsApi.retry(i.id))) onChanged();
            }}
          >
            <RotateCcw aria-hidden /> Retry now
          </Button>
          <Button
            size="xs"
            variant="outline"
            disabled={action.busy}
            onClick={async () => {
              if (await action.run(() => integrationsApi.update(i.id, { enabled: !i.enabled }))) onChanged();
            }}
          >
            <Power aria-hidden /> {i.enabled ? "Disable" : "Enable"}
          </Button>
          <Button size="xs" variant="outline" onClick={() => setEditing(true)}>
            <Pencil aria-hidden /> Configure
          </Button>
          <Button
            size="xs"
            variant="destructive"
            disabled={action.busy}
            onClick={async () => {
              if (!window.confirm(`Delete "${i.name}"? Stored readings are kept; the connection settings are removed.`))
                return;
              if ((await action.run(() => integrationsApi.remove(i.id))) !== undefined) onDeleted();
            }}
          >
            <Trash2 aria-hidden /> Delete
          </Button>
        </div>
      )}
      <ErrorNote error={action.error} />
      {probe && (
        <div
          role="status"
          className={cn(
            "rounded-md border px-3 py-2",
            probe.ok ? "border-success/50 bg-success/10" : "border-destructive/40 bg-destructive/10",
          )}
        >
          <p className="font-medium">
            {probe.ok ? "Test passed" : "Test failed"}: {probe.message}
            {probe.simulated && " (simulated connector: no external system was contacted)"}
          </p>
          {Object.keys(probe.detail).length > 0 && (
            <pre className="mt-1 overflow-x-auto font-mono text-[10px] text-muted-foreground">
              {JSON.stringify(probe.detail, null, 2)}
            </pre>
          )}
        </div>
      )}
      <div className="grid gap-3 lg:grid-cols-2">
        <div>
          <h3 className="mb-1 font-semibold">Counters</h3>
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 font-mono text-[11px]">
            {orderedCounters(i.counters).map(([k, v]) => (
              <div key={k} className="contents">
                <dt className="text-muted-foreground">{counterLabel(k)}</dt>
                <dd className="tabular-nums">{v ?? "—"}</dd>
              </div>
            ))}
          </dl>
          <h3 className="mb-1 mt-3 font-semibold">Configuration</h3>
          <pre className="max-h-64 overflow-auto rounded bg-background/60 p-2 font-mono text-[10px]">
            {JSON.stringify(i.config, null, 2)}
          </pre>
        </div>
        <div>
          <h3 className="mb-1 font-semibold">Recent events</h3>
          <ErrorNote error={events.error} />
          {events.data && events.data.length === 0 && <p className="text-muted-foreground">No events yet.</p>}
          <ul className="max-h-80 space-y-1 overflow-auto">
            {events.data?.map((ev, n) => (
              <li key={`${ev.at}-${n}`} className="border-b border-border/60 pb-1">
                <span
                  className={cn(
                    "font-mono text-[10px] uppercase",
                    ev.level === "error" ? "text-destructive" : ev.level === "warning" ? "text-warning" : "text-muted-foreground",
                  )}
                >
                  {ev.level}
                </span>{" "}
                <span className="text-muted-foreground">{fmtTime(ev.at)}</span>
                <span className="block">{ev.message}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </div>
  );
}

export function ConnectorsPanel({
  selected,
  onSelect,
  canManage,
}: {
  selected: string | null;
  onSelect: (id: string | null) => void;
  canManage: boolean;
}) {
  const list = useLoad((s) => integrationsApi.list(s));
  const catalog = useLoad((s) => integrationsApi.catalog(s));
  const [creating, setCreating] = useState(false);
  const current = list.data?.find((i) => i.id === selected) ?? null;

  return (
    <div className="grid gap-4 lg:grid-cols-[18rem_1fr]">
      <Section
        title="Integrations"
        actions={
          canManage && (
            <Button
              size="xs"
              onClick={() => {
                setCreating(true);
                onSelect(null);
              }}
            >
              <Plus aria-hidden /> New
            </Button>
          )
        }
      >
        <ErrorNote error={list.error} />
        {list.data?.length === 0 && <p className="text-xs text-muted-foreground">None configured yet.</p>}
        <ul className="space-y-1">
          {list.data?.map((i) => (
            <li key={i.id}>
              <button
                type="button"
                onClick={() => {
                  setCreating(false);
                  onSelect(i.id);
                }}
                className={cn(
                  "w-full rounded-md px-2 py-1.5 text-left text-xs hover:bg-secondary/60",
                  i.id === selected && "bg-secondary",
                )}
              >
                <span className="block font-medium">{i.name}</span>
                <span className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                  <IntegrationStatusChip status={i.status} /> {KIND_LABEL[i.kind]}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </Section>
      <Section
        title={creating ? "New integration" : (current?.name ?? "Select an integration")}
        description={
          creating
            ? "Connect a broker, an OPC UA server, a weather source or a simulated connector to one site."
            : undefined
        }
      >
        {creating && canManage ? (
          <IntegrationForm
            existing={null}
            catalog={catalog.data}
            onSaved={(i) => {
              setCreating(false);
              list.reload();
              onSelect(i.id);
            }}
            onCancel={() => setCreating(false)}
          />
        ) : current ? (
          <IntegrationDetail
            key={current.id}
            integration={current}
            canManage={canManage}
            catalog={catalog.data}
            onChanged={list.reload}
            onDeleted={() => {
              onSelect(null);
              list.reload();
            }}
          />
        ) : (
          <p className="text-xs text-muted-foreground">
            Pick one on the left to see its status, counters and recent events.
          </p>
        )}
      </Section>
    </div>
  );
}

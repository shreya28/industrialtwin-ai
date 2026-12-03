"use client";

import { Ban, Plus } from "lucide-react";
import { useState, type FormEvent } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { ErrorNote, Field, Input, useAction } from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import { fmtTime, OneTimeSecret, Section, useLoad } from "@/components/integrations/common";
import { config } from "@/lib/config";
import { ago, integrationsApi, type ApiKey, type ApiKeyCreated } from "@/lib/integrations";
import { cn } from "@/lib/utils";

function CreateKeyForm({ onCreated }: { onCreated: (k: ApiKeyCreated) => void }) {
  const { me } = useAuth();
  const catalog = useLoad((s) => integrationsApi.catalog(s));
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<string[]>(["machines:read"]);
  const [allSites, setAllSites] = useState(false);
  const [siteIds, setSiteIds] = useState<string[]>([]);
  const [expires, setExpires] = useState("");
  const action = useAction();

  const toggle = (list: string[], v: string) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const created = await action.run(() =>
      integrationsApi.apiKeys.create({
        name,
        scopes,
        all_sites: allSites,
        site_ids: allSites ? [] : siteIds,
        expires_at: expires ? new Date(`${expires}T23:59:59`).toISOString() : null,
      }),
    );
    if (created) {
      onCreated(created);
      setName("");
    }
  };

  return (
    <form className="space-y-3 text-xs" onSubmit={submit}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Name (who uses it)">
          <Input value={name} onChange={(e) => setName(e.target.value)} required maxLength={120} />
        </Field>
        <Field label="Expires (optional)">
          <Input type="date" value={expires} onChange={(e) => setExpires(e.target.value)} />
        </Field>
      </div>
      <fieldset>
        <legend className="mb-1 font-medium">Scopes: what the key may do</legend>
        <div className="grid gap-1 sm:grid-cols-2">
          {catalog.data?.scopes.map((s) => (
            <label key={s.scope} className="flex items-start gap-2">
              <input
                type="checkbox"
                className="mt-0.5"
                checked={scopes.includes(s.scope)}
                onChange={() => setScopes((v) => toggle(v, s.scope))}
              />
              <span>
                <code className="font-mono">{s.scope}</code>
                <span className="block text-[11px] text-muted-foreground">{s.description}</span>
              </span>
            </label>
          ))}
        </div>
      </fieldset>
      <fieldset>
        <legend className="mb-1 font-medium">Sites: where it may do it</legend>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={allSites} onChange={(e) => setAllSites(e.target.checked)} />
          Every site, including sites added later
        </label>
        {!allSites && (
          <div className="mt-1 grid gap-1 sm:grid-cols-2">
            {me?.sites
              .filter((s) => !s.archived)
              .map((s) => (
                <label key={s.id} className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={siteIds.includes(s.id)}
                    onChange={() => setSiteIds((v) => toggle(v, s.id))}
                  />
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
        disabled={action.busy || !name || scopes.length === 0 || (!allSites && siteIds.length === 0)}
      >
        Create key
      </Button>
    </form>
  );
}

function KeyRequests({ id }: { id: string }) {
  const { data, error } = useLoad((s) => integrationsApi.apiKeys.requests(id, s), [id]);
  return (
    <div className="mt-2">
      <ErrorNote error={error} />
      {data?.length === 0 && <p className="text-[11px] text-muted-foreground">No requests recorded.</p>}
      {data && data.length > 0 && (
        <table className="w-full text-left font-mono text-[10px]">
          <tbody>
            {data.slice(0, 50).map((r, n) => (
              <tr key={`${r.at}-${n}`} className="border-t border-border/60">
                <td className="py-0.5 pr-2 text-muted-foreground">{fmtTime(r.at)}</td>
                <td className="pr-2">{r.method}</td>
                <td className="pr-2 break-all">{r.path}</td>
                <td className={cn("pr-2", r.status_code >= 400 && "text-destructive")}>{r.status_code}</td>
                <td className="text-muted-foreground">{r.duration_ms} ms</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function KeyRow({ k, onChanged }: { k: ApiKey; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const action = useAction();
  return (
    <li className="border-t border-border py-2 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{k.name}</span>
        <code className="font-mono text-[11px] text-muted-foreground">itw_{k.prefix}_…</code>
        <span className={cn("text-[11px]", k.active ? "text-success" : "text-muted-foreground")}>
          {k.revoked_at ? "Revoked" : k.active ? "Active" : "Expired"}
        </span>
        <span className="ml-auto flex gap-2">
          <Button size="xs" variant="ghost" onClick={() => setOpen((v) => !v)}>
            {open ? "Hide requests" : "Requests"}
          </Button>
          {!k.revoked_at && (
            <Button
              size="xs"
              variant="destructive"
              disabled={action.busy}
              onClick={async () => {
                if (!window.confirm(`Revoke "${k.name}"? Applications using it stop working at once.`)) return;
                if (await action.run(() => integrationsApi.apiKeys.revoke(k.id))) onChanged();
              }}
            >
              <Ban aria-hidden /> Revoke
            </Button>
          )}
        </span>
      </div>
      <p className="text-[11px] text-muted-foreground">
        {k.scopes.join(", ")} · {k.all_sites ? "all sites" : `${k.site_ids.length} site(s)`} · {k.rate_limit_per_minute}
        /min · last used {ago(k.last_used_at)} · {k.requests_24h} requests (24 h)
        {k.expires_at && ` · expires ${fmtTime(k.expires_at)}`}
      </p>
      <ErrorNote error={action.error} />
      {open && <KeyRequests id={k.id} />}
    </li>
  );
}

export function ApiKeysPanel() {
  const list = useLoad((s) => integrationsApi.apiKeys.list(s));
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<ApiKeyCreated | null>(null);
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Section
        title="API keys"
        description={
          <>
            For external applications calling the public API at{" "}
            <code className="font-mono">{config.apiBaseUrl}/api/v1/public</code> with an{" "}
            <code className="font-mono">X-API-Key</code> header. Every request is recorded. Keys never reach admin
            endpoints.
          </>
        }
        actions={
          <Button size="xs" onClick={() => setCreating((v) => !v)}>
            <Plus aria-hidden /> New key
          </Button>
        }
      >
        {created && (
          <OneTimeSecret label={`API key "${created.name}"`} value={created.key} onDone={() => setCreated(null)} />
        )}
        <ErrorNote error={list.error} />
        {list.data?.length === 0 && <p className="text-xs text-muted-foreground">No keys yet.</p>}
        <ul>{list.data?.map((k) => <KeyRow key={k.id} k={k} onChanged={list.reload} />)}</ul>
      </Section>
      {creating && (
        <Section title="New API key" description="The full key is shown once. Only its hash is stored.">
          <CreateKeyForm
            onCreated={(k) => {
              setCreated(k);
              setCreating(false);
              list.reload();
            }}
          />
        </Section>
      )}
    </div>
  );
}

"use client";

import { Archive, ArchiveRestore, Pencil, Plus, Save, X } from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import {
  ErrorNote,
  Field,
  Input,
  useAction,
} from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import { orgApi, type Site } from "@/lib/auth";
import { formatDate } from "@/lib/operations";

const TIMEZONES = (() => {
  try {
    return Intl.supportedValuesOf("timeZone");
  } catch {
    return ["UTC"];
  }
})();

export function OrganizationPanel() {
  const { me, can, refresh } = useAuth();
  const [name, setName] = useState(me?.organization.name ?? "");
  const [saved, setSaved] = useState(false);
  const action = useAction();
  const allowed = can("org.manage");

  const save = async (e: FormEvent) => {
    e.preventDefault();
    const out = await action.run(() => orgApi.update(name.trim()));
    if (out) {
      setSaved(true);
      await refresh();
    }
  };

  return (
    <div className="space-y-4">
      <section className="rounded-lg border border-border bg-card/60 p-4">
        <h2 className="text-sm font-semibold">Organization</h2>
        <p className="text-[11px] text-muted-foreground">
          Every site, machine and person belongs to one organization; nothing is
          shared across organizations.
        </p>
        <form className="mt-3 flex flex-wrap items-end gap-3" onSubmit={save}>
          <Field label="Name" className="w-72">
            <Input
              value={name}
              onChange={(e) => {
                setName(e.target.value);
                setSaved(false);
              }}
              disabled={!allowed}
              required
            />
          </Field>
          <Field label="Identifier">
            <Input
              value={me?.organization.slug ?? ""}
              disabled
              className="w-40 font-mono"
            />
          </Field>
          {allowed ? (
            <Button
              type="submit"
              size="sm"
              disabled={
                action.busy || !name.trim() || name === me?.organization.name
              }
            >
              <Save /> Save
            </Button>
          ) : (
            <p className="text-[11px] text-muted-foreground">
              Only organization admins can rename it.
            </p>
          )}
          {saved && <span className="text-[11px] text-success">Saved</span>}
        </form>
        <div className="mt-2">
          <ErrorNote error={action.error} />
        </div>
      </section>
      <SitesPanel />
    </div>
  );
}

function SiteForm({
  initial,
  onDone,
  onCancel,
  codeEditable,
}: {
  initial?: Site;
  onDone: () => void;
  onCancel: () => void;
  codeEditable: boolean;
}) {
  const [code, setCode] = useState(initial?.code ?? "");
  const [name, setName] = useState(initial?.name ?? "");
  const [location, setLocation] = useState(initial?.location ?? "");
  const [timezone, setTimezone] = useState(initial?.timezone ?? "UTC");
  const action = useAction();

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const body = {
      code: code.trim(),
      name: name.trim(),
      location: location.trim() || null,
      timezone,
    };
    const out = await action.run(() =>
      initial
        ? orgApi.sites.update(
            initial.id,
            codeEditable ? body : { ...body, code: undefined },
          )
        : orgApi.sites.create(body),
    );
    if (out) onDone();
  };

  return (
    <form
      onSubmit={submit}
      className="space-y-2 rounded-md border border-border bg-background/40 p-3"
    >
      <div className="flex flex-wrap items-end gap-3">
        <Field label="Code (telemetry topic id)" className="w-40">
          <Input
            value={code}
            onChange={(e) => setCode(e.target.value.toUpperCase())}
            disabled={!codeEditable}
            required
            className="font-mono"
            placeholder="CHN-01"
          />
        </Field>
        <Field label="Name" className="w-56">
          <Input
            value={name}
            onChange={(e) => setName(e.target.value)}
            required
          />
        </Field>
        <Field label="Location" className="w-56">
          <Input
            value={location}
            onChange={(e) => setLocation(e.target.value)}
          />
        </Field>
        <Field label="Time zone" className="w-48">
          <Input
            list="timezones"
            value={timezone}
            onChange={(e) => setTimezone(e.target.value)}
            required
          />
        </Field>
        <datalist id="timezones">
          {TIMEZONES.map((tz) => (
            <option key={tz} value={tz} />
          ))}
        </datalist>
        <Button type="submit" size="sm" disabled={action.busy}>
          <Save /> {initial ? "Save" : "Create site"}
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>
          <X /> Cancel
        </Button>
      </div>
      <ErrorNote error={action.error} />
    </form>
  );
}

export function SitesPanel() {
  const { me, can, refresh: refreshMe } = useAuth();
  const [sites, setSites] = useState<Site[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | "new" | null>(null);
  const [tick, setTick] = useState(0);
  const action = useAction();
  const admin = can("org.manage");

  useEffect(() => {
    const controller = new AbortController();
    orgApi.sites
      .list({ include_archived: true, limit: 200 }, controller.signal)
      .then(
        (p) => {
          setSites(p.items);
          setError(null);
        },
        (e: unknown) => {
          if (!controller.signal.aborted)
            setError(e instanceof Error ? e.message : "Failed to load sites");
        },
      );
    return () => controller.abort();
  }, [tick]);

  const changed = useCallback(() => {
    setEditing(null);
    setTick((t) => t + 1);
    void refreshMe();
  }, [refreshMe]);

  if (!me) return null;
  return (
    <section className="rounded-lg border border-border bg-card/60 p-4">
      <div className="flex items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold">Sites</h2>
          <p className="text-[11px] text-muted-foreground">
            {admin
              ? "Archived sites stay readable but accept no changes and stop ingesting telemetry."
              : "The sites you can reach. Organization admins add and archive sites."}
          </p>
        </div>
        {admin && editing !== "new" && (
          <Button size="sm" onClick={() => setEditing("new")}>
            <Plus /> New site
          </Button>
        )}
      </div>
      <div className="mt-3 space-y-2">
        {editing === "new" && (
          <SiteForm
            onDone={changed}
            onCancel={() => setEditing(null)}
            codeEditable
          />
        )}
        <ErrorNote error={error ?? action.error} />
        <div className="overflow-x-auto rounded-md border border-border">
          <table className="w-full min-w-[640px] text-left text-xs">
            <thead className="bg-secondary/40 text-[11px] text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">Code</th>
                <th className="px-3 py-2 font-medium">Name</th>
                <th className="px-3 py-2 font-medium">Location</th>
                <th className="px-3 py-2 font-medium">Time zone</th>
                <th className="px-3 py-2 font-medium">Status</th>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody>
              {sites?.map((s) =>
                editing === s.id ? (
                  <tr key={s.id} className="border-t border-border">
                    <td colSpan={6} className="p-2">
                      <SiteForm
                        initial={s}
                        onDone={changed}
                        onCancel={() => setEditing(null)}
                        codeEditable={admin}
                      />
                    </td>
                  </tr>
                ) : (
                  <tr key={s.id} className="border-t border-border">
                    <td className="px-3 py-2 font-mono">{s.code}</td>
                    <td className="px-3 py-2">{s.name}</td>
                    <td className="px-3 py-2 text-muted-foreground">
                      {s.location ?? "—"}
                    </td>
                    <td className="px-3 py-2 text-muted-foreground">
                      {s.timezone}
                    </td>
                    <td className="px-3 py-2">
                      {s.archived_at ? (
                        <span className="text-muted-foreground">
                          Archived {formatDate(s.archived_at)}
                        </span>
                      ) : (
                        <span className="text-success">Active</span>
                      )}
                    </td>
                    <td className="px-3 py-2">
                      <div className="flex justify-end gap-1">
                        {can("site.edit", s.id) && !s.archived_at && (
                          <Button
                            size="xs"
                            variant="ghost"
                            onClick={() => setEditing(s.id)}
                          >
                            <Pencil /> Edit
                          </Button>
                        )}
                        {admin &&
                          (s.archived_at ? (
                            <Button
                              size="xs"
                              variant="outline"
                              disabled={action.busy}
                              onClick={async () =>
                                (await action.run(() =>
                                  orgApi.sites.restore(s.id),
                                )) && changed()
                              }
                            >
                              <ArchiveRestore /> Restore
                            </Button>
                          ) : (
                            <Button
                              size="xs"
                              variant="destructive"
                              disabled={action.busy}
                              onClick={async () => {
                                if (
                                  !window.confirm(
                                    `Archive ${s.name}? It becomes read-only and its telemetry is no longer ingested. You can restore it later.`,
                                  )
                                )
                                  return;
                                if (
                                  await action.run(() =>
                                    orgApi.sites.archive(s.id),
                                  )
                                )
                                  changed();
                              }}
                            >
                              <Archive /> Archive
                            </Button>
                          ))}
                      </div>
                    </td>
                  </tr>
                ),
              )}
              {sites?.length === 0 && (
                <tr>
                  <td
                    colSpan={6}
                    className="px-3 py-6 text-center text-muted-foreground"
                  >
                    {admin
                      ? "No sites yet. Create the first one."
                      : "You have no sites yet."}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}

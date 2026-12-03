"use client";

import { Boxes, Loader2 } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { RoleBadge } from "@/components/auth/access";
import { ErrorNote, Field, Input } from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import { authApi, safeNext, type InvitationPreview } from "@/lib/auth";
import { formatDate } from "@/lib/operations";

const MIN_PASSWORD = 12;

function AuthCard({
  title,
  subtitle,
  children,
}: {
  title: string;
  subtitle?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="bg-grid grid min-h-screen place-items-center p-4">
      <div className="w-full max-w-sm rounded-xl border border-border bg-card/90 p-6 shadow-lg">
        <div className="mb-5 flex items-center gap-2.5">
          <div className="grid size-8 place-items-center rounded-md bg-gradient-to-br from-primary to-accent">
            <Boxes className="size-4 text-primary-foreground" aria-hidden />
          </div>
          <div className="leading-tight">
            <p className="text-sm font-semibold tracking-tight">
              IndustrialTwin
            </p>
            <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-accent">
              AI Platform
            </p>
          </div>
        </div>
        <h1 className="text-base font-semibold">{title}</h1>
        {subtitle && (
          <div className="mt-1 text-xs text-muted-foreground">{subtitle}</div>
        )}
        <div className="mt-5">{children}</div>
      </div>
    </div>
  );
}

export function SignIn() {
  const router = useRouter();
  const params = useSearchParams();
  const { me, refresh } = useAuth();
  const next = safeNext(params.get("next"));
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Already signed in (e.g. opened /login in a second tab): go on.
  useEffect(() => {
    if (me) router.replace(next);
  }, [me, next, router]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await authApi.login(email.trim(), password);
      await refresh();
      router.replace(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed");
      setPassword("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthCard
      title="Sign in"
      subtitle="Accounts are created by invitation from your organization admin."
    >
      <form className="space-y-3" onSubmit={submit}>
        <Field label="Email">
          <Input
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            autoFocus
          />
        </Field>
        <Field label="Password">
          <Input
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </Field>
        <ErrorNote error={error} />
        <Button
          type="submit"
          className="w-full"
          disabled={busy || !email || !password}
        >
          {busy && <Loader2 className="animate-spin" />}
          Sign in
        </Button>
      </form>
    </AuthCard>
  );
}

export function AcceptInvitation() {
  const router = useRouter();
  const params = useSearchParams();
  const { refresh } = useAuth();
  const token = params.get("token") ?? "";
  const [invite, setInvite] = useState<InvitationPreview | null>(null);
  const [loadError, setLoadError] = useState<string | null>(
    token ? null : "This link has no invitation token.",
  );
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    authApi.invitation(token, controller.signal).then(
      (p) => {
        setInvite(p);
        setName(p.name);
      },
      (e: unknown) => {
        if (!controller.signal.aborted)
          setLoadError(e instanceof Error ? e.message : "Invitation not found");
      },
    );
    return () => controller.abort();
  }, [token]);

  const mismatch = confirm.length > 0 && confirm !== password;
  const tooShort = password.length > 0 && password.length < MIN_PASSWORD;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (mismatch || tooShort) return;
    setBusy(true);
    setError(null);
    try {
      await authApi.acceptInvitation({
        token,
        password,
        name: name.trim() || null,
      });
      await refresh();
      router.replace("/");
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Could not accept the invitation",
      );
    } finally {
      setBusy(false);
    }
  };

  if (loadError) {
    return (
      <AuthCard title="Invitation unavailable">
        <ErrorNote error={loadError} />
        <p className="mt-3 text-xs text-muted-foreground">
          Invitation links work once and expire. Ask the person who invited you
          for a new one.
        </p>
      </AuthCard>
    );
  }
  if (!invite) {
    return (
      <AuthCard title="Opening invitation…">
        <Loader2
          className="size-4 animate-spin text-muted-foreground"
          aria-hidden
        />
      </AuthCard>
    );
  }
  return (
    <AuthCard
      title={`Join ${invite.organization}`}
      subtitle={
        <span className="flex flex-wrap items-center gap-1.5">
          {invite.email} · <RoleBadge role={invite.role} /> · expires{" "}
          {formatDate(invite.expires_at)}
        </span>
      }
    >
      <form className="space-y-3" onSubmit={submit}>
        <Field label="Your name">
          <Input
            value={name}
            onChange={(e) => setName(e.target.value)}
            autoComplete="name"
            required
          />
        </Field>
        <Field
          label={`Choose a password (at least ${MIN_PASSWORD} characters)`}
        >
          <Input
            type="password"
            autoComplete="new-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            aria-invalid={tooShort || undefined}
          />
        </Field>
        <Field label="Repeat password">
          <Input
            type="password"
            autoComplete="new-password"
            required
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
            aria-invalid={mismatch || undefined}
          />
        </Field>
        {tooShort && (
          <p className="text-[11px] text-warning">
            Use at least {MIN_PASSWORD} characters.
          </p>
        )}
        {mismatch && (
          <p className="text-[11px] text-warning">
            The passwords do not match.
          </p>
        )}
        <ErrorNote error={error} />
        <Button
          type="submit"
          className="w-full"
          disabled={busy || !password || mismatch || tooShort}
        >
          {busy && <Loader2 className="animate-spin" />}
          Create account and sign in
        </Button>
      </form>
    </AuthCard>
  );
}

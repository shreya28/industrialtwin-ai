"use client";

import { Boxes, Loader2 } from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import {
  createContext,
  Fragment,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import { ApiError, setSiteScope, UNAUTHORIZED_EVENT } from "@/lib/api";
import { authApi, can, type Me, type Permission } from "@/lib/auth";

/** Pages reachable without a session. */
const PUBLIC_PATHS = ["/login", "/invite"];
const SITE_KEY = "industrialtwin.site";

type AuthState = {
  me: Me | null;
  /** The site chosen in the header; null = all of the caller's sites. */
  siteId: string | null;
  setSiteId: (id: string | null) => void;
  can: (permission: Permission, siteId?: string | null) => boolean;
  refresh: () => Promise<void>;
  signOut: () => Promise<void>;
};

const AuthContext = createContext<AuthState | null>(null);

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}

function readStoredSite(): string | null {
  try {
    return window.localStorage.getItem(SITE_KEY);
  } catch {
    return null;
  }
}

function storeSite(id: string | null): void {
  try {
    if (id) window.localStorage.setItem(SITE_KEY, id);
    else window.localStorage.removeItem(SITE_KEY);
  } catch {
    // storage unavailable: the choice lasts until reload
  }
}

/**
 * Loads the signed-in user (GET /auth/me) and keeps the site selection. Pages other than
 * sign-in and invitation acceptance render only with a session; a 401 from any request
 * returns to the sign-in page. The UI hides what a role cannot do, but the API enforces it.
 */
export function AuthProvider({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const isPublic = PUBLIC_PATHS.some(
    (p) => pathname === p || pathname.startsWith(`${p}/`),
  );
  const [me, setMe] = useState<Me | null>(null);
  const [status, setStatus] = useState<
    "loading" | "ready" | "signed_out" | "error"
  >("loading");
  const [error, setError] = useState<string | null>(null);
  const [siteId, setSite] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const next = await authApi.me();
      setMe(next);
      // Keep a stored site only if it is still reachable.
      const stored = readStoredSite();
      const valid =
        stored && next.sites.some((s) => s.id === stored) ? stored : null;
      setSiteScope(valid);
      setSite(valid);
      setStatus("ready");
      setError(null);
    } catch (e) {
      setMe(null);
      if (e instanceof ApiError && e.status === 401) setStatus("signed_out");
      else {
        setStatus("error");
        setError(e instanceof Error ? e.message : "Could not reach the API");
      }
    }
  }, []);

  useEffect(() => {
    const first = setTimeout(() => void load(), 0);
    return () => clearTimeout(first);
  }, [load]);

  useEffect(() => {
    const onUnauthorized = () => {
      setMe(null);
      setStatus("signed_out");
    };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, []);

  useEffect(() => {
    if (status === "signed_out" && !isPublic) {
      const next = `${window.location.pathname}${window.location.search}`;
      router.replace(`/login?next=${encodeURIComponent(next)}`);
    }
  }, [status, isPublic, router]);

  const setSiteId = useCallback((id: string | null) => {
    storeSite(id);
    setSiteScope(id);
    setSite(id);
  }, []);

  const signOut = useCallback(async () => {
    await authApi.logout().catch(() => undefined);
    setSiteScope(null);
    setMe(null);
    setStatus("signed_out");
  }, []);

  const value = useMemo<AuthState>(
    () => ({
      me,
      siteId,
      setSiteId,
      can: (permission, site) => can(me, permission, site),
      refresh: load,
      signOut,
    }),
    [me, siteId, setSiteId, load, signOut],
  );

  let body: ReactNode = children;
  if (!isPublic && status !== "ready") {
    body =
      status === "error" ? (
        <Splash>
          <p className="text-sm text-destructive">{error}</p>
          <button
            type="button"
            className="text-xs text-primary underline-offset-4 hover:underline"
            onClick={() => void load()}
          >
            Try again
          </button>
        </Splash>
      ) : (
        <Splash>
          <Loader2
            className="size-4 animate-spin text-muted-foreground"
            aria-hidden
          />
          <p className="text-xs text-muted-foreground">
            {status === "signed_out"
              ? "Opening sign-in…"
              : "Checking your session…"}
          </p>
        </Splash>
      );
  }

  return <AuthContext.Provider value={value}>{body}</AuthContext.Provider>;
}

function Splash({ children }: { children: ReactNode }) {
  return (
    <div className="bg-grid grid min-h-screen place-items-center p-6">
      <div className="flex flex-col items-center gap-3 text-center">
        <div className="grid size-10 place-items-center rounded-md bg-gradient-to-br from-primary to-accent">
          <Boxes className="size-5 text-primary-foreground" aria-hidden />
        </div>
        {children}
      </div>
    </div>
  );
}

/** Re-mounts its children when the selected site changes, so every view refetches. */
export function SiteScoped({ children }: { children: ReactNode }) {
  const { siteId } = useAuth();
  return <Fragment key={siteId ?? "all"}>{children}</Fragment>;
}

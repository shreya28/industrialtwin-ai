import Link from "next/link";
import type { ReactNode } from "react";

import { SiteScoped } from "@/components/auth/auth-provider";
import { SiteSelector, UserMenu } from "@/components/auth/access";
import { AppSidebar, NAV } from "@/components/layout/app-sidebar";
import { OpsHeaderControls } from "@/components/operations/header-controls";
import { cn } from "@/lib/utils";

/** Page chrome: sidebar (desktop), tab strip (mobile), header and content area. */
export function AppShell({
  activeHref,
  title,
  icon,
  actions,
  children,
}: {
  activeHref: string;
  title: string;
  icon: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="flex min-h-screen">
      <AppSidebar activeHref={activeHref} />
      <div className="bg-grid flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-10 flex h-16 items-center gap-3 border-b border-border bg-background/85 px-4 backdrop-blur md:px-6">
          {icon}
          <h1 className="truncate text-sm font-semibold tracking-tight">{title}</h1>
          <div className="ml-auto flex items-center gap-2">
            {actions}
            <SiteSelector />
            <OpsHeaderControls />
            <UserMenu />
          </div>
        </header>
        <nav
          className="flex gap-1 overflow-x-auto border-b border-border px-4 py-2 md:hidden"
          aria-label="Primary"
        >
          {NAV.filter((n) => n.available).map((n) => (
            <Link
              key={n.href}
              href={n.href}
              aria-current={n.href === activeHref ? "page" : undefined}
              className={cn(
                "shrink-0 rounded-md px-3 py-1.5 text-xs",
                n.href === activeHref
                  ? "bg-secondary text-foreground"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              {n.label}
            </Link>
          ))}
        </nav>
        <main className="mx-auto w-full max-w-7xl flex-1 space-y-6 p-4 md:p-6">
          <SiteScoped>{children}</SiteScoped>
        </main>
      </div>
    </div>
  );
}

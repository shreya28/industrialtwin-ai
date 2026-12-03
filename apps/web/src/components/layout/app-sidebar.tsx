import Link from "next/link";
import {
  Activity,
  BarChart3,
  Bot,
  Boxes,
  Cable,
  BrainCircuit,
  Factory,
  FlaskConical,
  LayoutDashboard,
  Settings,
  Siren,
  ScanSearch,
  SlidersHorizontal,
  Wrench,
  type LucideIcon,
} from "lucide-react";

import { cn } from "@/lib/utils";

export type NavItem = {
  label: string;
  href: string;
  icon: LucideIcon;
  /** Only routes that exist are enabled — no placeholder pages. */
  available: boolean;
};

export const NAV: NavItem[] = [
  { label: "Fleet", href: "/fleet", icon: Factory, available: true },
  { label: "Overview", href: "/", icon: LayoutDashboard, available: true },
  { label: "Digital Twin", href: "/twin", icon: Boxes, available: true },
  { label: "Monitoring", href: "/monitoring", icon: Activity, available: true },
  { label: "Simulator", href: "/simulator", icon: SlidersHorizontal, available: true },
  { label: "AI Insights", href: "/insights", icon: BrainCircuit, available: true },
  { label: "Anomalies", href: "/anomalies", icon: ScanSearch, available: true },
  { label: "Simulation Lab", href: "/simulation", icon: FlaskConical, available: true },
  { label: "Operations", href: "/operations", icon: Siren, available: true },
  { label: "Maintenance", href: "/maintenance", icon: Wrench, available: true },
  { label: "Analytics", href: "/analytics", icon: BarChart3, available: true },
  { label: "Copilot", href: "/copilot", icon: Bot, available: true },
  { label: "Integrations", href: "/integrations", icon: Cable, available: true },
  { label: "Settings", href: "/settings", icon: Settings, available: true },
];

export function AppSidebar({ activeHref }: { activeHref: string }) {
  return (
    <aside className="hidden w-60 shrink-0 flex-col border-r border-sidebar-border bg-sidebar md:flex">
      <div className="flex h-16 items-center gap-2.5 border-b border-sidebar-border px-5">
        <div className="grid size-8 place-items-center rounded-md bg-gradient-to-br from-primary to-accent">
          <Boxes className="size-4 text-primary-foreground" aria-hidden />
        </div>
        <div className="leading-tight">
          <p className="text-sm font-semibold tracking-tight">IndustrialTwin</p>
          <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-accent">AI Platform</p>
        </div>
      </div>

      <nav className="flex-1 space-y-1 p-3" aria-label="Primary">
        <p className="px-2 pb-2 pt-1 text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
          Workspace
        </p>
        {NAV.map((item) => {
          const Icon = item.icon;
          const active = item.href === activeHref;
          const classes = cn(
            "flex items-center gap-3 rounded-md px-2.5 py-2 text-sm transition-colors",
            active && "bg-sidebar-accent text-sidebar-accent-foreground",
            !active && item.available && "text-sidebar-foreground/80 hover:bg-sidebar-accent/60",
            !item.available && "cursor-not-allowed text-sidebar-foreground/40",
          );
          const content = (
            <>
              <Icon className={cn("size-4", active && "text-accent")} aria-hidden />
              <span className="flex-1">{item.label}</span>
              {!item.available && (
                <span className="rounded border border-sidebar-border px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-wider">
                  Soon
                </span>
              )}
            </>
          );
          return item.available ? (
            <Link key={item.href} href={item.href} className={classes} aria-current={active ? "page" : undefined}>
              {content}
            </Link>
          ) : (
            <span key={item.href} className={classes} aria-disabled="true">
              {content}
            </span>
          );
        })}
      </nav>

      <div className="border-t border-sidebar-border p-4">
        <p className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">Build</p>
        <p className="font-mono text-xs text-sidebar-foreground/80">v0.3.0 · digital twin</p>
      </div>
    </aside>
  );
}

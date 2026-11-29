import Link from "next/link";
import { Boxes, BrainCircuit, Gauge, LayoutDashboard, Radio, Wrench } from "lucide-react";

import { SystemStatus } from "@/components/dashboard/system-status";
import { AppShell } from "@/components/layout/app-shell";
import { TwinPreview } from "@/components/twin/twin-preview";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

const CAPABILITIES = [
  {
    icon: Radio,
    title: "Telemetry ingestion",
    body: "MQTT pipeline from the Python sensor simulator into TimescaleDB hypertables.",
    href: "/monitoring",
  },
  {
    icon: Gauge,
    title: "Anomaly detection",
    body: "Isolation Forest baseline and an LSTM autoencoder on multivariate sensor windows.",
    href: null,
  },
  {
    icon: Wrench,
    title: "Predictive maintenance",
    body: "Remaining-useful-life estimation with XGBoost, explained per prediction with SHAP.",
    href: null,
  },
  {
    icon: BrainCircuit,
    title: "Adaptive optimisation",
    body: "Continuous retraining on operator feedback to tune operating set-points.",
    href: null,
  },
] as const;

export default function OverviewPage() {
  return (
    <AppShell
      activeHref="/"
      title="Plant overview"
      icon={<LayoutDashboard className="size-4 text-accent" aria-hidden />}
      actions={
        <Badge variant="outline" className="font-mono text-[10px] uppercase tracking-wider">
          Simulation mode
        </Badge>
      }
    >
      <section>
        <p className="font-mono text-xs uppercase tracking-[0.2em] text-accent">Digital twin workspace</p>
        <h2 className="mt-2 text-2xl font-semibold tracking-tight md:text-3xl">
          Self-learning industrial digital twin
        </h2>
        <p className="mt-2 max-w-2xl text-sm text-muted-foreground">
          Predictive maintenance, anomaly detection and adaptive operational optimisation for rotating
          equipment — driven by simulated sensor data today, real IoT hardware later.
        </p>
        <Link
          href="/twin"
          className="mt-4 inline-flex items-center gap-2 rounded-md bg-primary px-3 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90"
        >
          <Boxes className="size-4" aria-hidden /> Open the live digital twin
        </Link>
      </section>

      <section className="grid gap-6 lg:grid-cols-[1fr_340px]">
        <TwinPreview />
        <SystemStatus />
      </section>

      <section>
        <div className="mb-3 flex items-baseline justify-between">
          <h3 className="text-sm font-semibold">Platform capabilities</h3>
          <span className="font-mono text-[11px] text-muted-foreground">Roadmap</span>
        </div>
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {CAPABILITIES.map(({ icon: Icon, title, body, href }) => (
            <Card key={title} size="sm" className="border border-border bg-card/70 ring-0">
              <CardHeader>
                <div className="mb-2 grid size-8 place-items-center rounded-md bg-primary/15">
                  <Icon className="size-4 text-primary" aria-hidden />
                </div>
                <CardTitle className="text-sm">{title}</CardTitle>
                <CardDescription className="text-xs leading-relaxed">{body}</CardDescription>
              </CardHeader>
              <CardContent>
                {href ? (
                  <Link href={href} className="inline-flex">
                    <Badge className="font-mono text-[10px] uppercase tracking-wider">Live · open</Badge>
                  </Link>
                ) : (
                  <Badge variant="secondary" className="font-mono text-[10px] uppercase tracking-wider">
                    In development
                  </Badge>
                )}
              </CardContent>
            </Card>
          ))}
        </div>
      </section>
    </AppShell>
  );
}

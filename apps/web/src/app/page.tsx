import { Activity, BrainCircuit, Gauge, Radio, Wrench } from "lucide-react";

import { SystemStatus } from "@/components/dashboard/system-status";
import { AppSidebar } from "@/components/layout/app-sidebar";
import { TwinPreview } from "@/components/twin/twin-preview";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

const CAPABILITIES = [
  {
    icon: Radio,
    title: "Telemetry ingestion",
    body: "MQTT pipeline from the Python sensor simulator into TimescaleDB hypertables.",
  },
  {
    icon: Gauge,
    title: "Anomaly detection",
    body: "Isolation Forest baseline and an LSTM autoencoder on multivariate sensor windows.",
  },
  {
    icon: Wrench,
    title: "Predictive maintenance",
    body: "Remaining-useful-life estimation with XGBoost, explained per prediction with SHAP.",
  },
  {
    icon: BrainCircuit,
    title: "Adaptive optimisation",
    body: "Continuous retraining on operator feedback to tune operating set-points.",
  },
] as const;

export default function OverviewPage() {
  return (
    <div className="flex min-h-screen">
      <AppSidebar activeHref="/" />

      <div className="bg-grid flex min-w-0 flex-1 flex-col">
        <header className="flex h-16 items-center gap-3 border-b border-border bg-background/80 px-6 backdrop-blur">
          <Activity className="size-4 text-accent" aria-hidden />
          <h1 className="text-sm font-semibold tracking-tight">Plant overview</h1>
          <Badge variant="outline" className="ml-auto font-mono text-[10px] uppercase tracking-wider">
            Simulation mode
          </Badge>
        </header>

        <main className="mx-auto w-full max-w-7xl flex-1 space-y-6 p-4 md:p-6">
          <section>
            <p className="font-mono text-xs uppercase tracking-[0.2em] text-accent">Digital twin workspace</p>
            <h2 className="mt-2 text-2xl font-semibold tracking-tight md:text-3xl">
              Self-learning industrial digital twin
            </h2>
            <p className="mt-2 max-w-2xl text-sm text-muted-foreground">
              Predictive maintenance, anomaly detection and adaptive operational optimisation for rotating
              equipment — driven by simulated sensor data today, real IoT hardware later.
            </p>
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
              {CAPABILITIES.map(({ icon: Icon, title, body }) => (
                <Card key={title} size="sm" className="border border-border bg-card/70 ring-0">
                  <CardHeader>
                    <div className="mb-2 grid size-8 place-items-center rounded-md bg-primary/15">
                      <Icon className="size-4 text-primary" aria-hidden />
                    </div>
                    <CardTitle className="text-sm">{title}</CardTitle>
                    <CardDescription className="text-xs leading-relaxed">{body}</CardDescription>
                  </CardHeader>
                  <CardContent>
                    <Badge variant="secondary" className="font-mono text-[10px] uppercase tracking-wider">
                      In development
                    </Badge>
                  </CardContent>
                </Card>
              ))}
            </div>
          </section>
        </main>
      </div>
    </div>
  );
}

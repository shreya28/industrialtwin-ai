import type { SensorContribution } from "@/lib/api";
import { SENSOR_LABEL } from "@/lib/anomalies";

// One series (share per sensor): a single validated hue, values as direct labels.
const BAR_COLOR = "#3987e5";

/** Sensor contribution analysis: SHAP shares of the anomaly score (association, not cause). */
export function ContributionBars({
  contributions,
  note = true,
}: {
  contributions: SensorContribution[];
  note?: boolean;
}) {
  if (!contributions.length) {
    return (
      <p className="text-xs text-muted-foreground">
        No sensor stands out (data quality issue).
      </p>
    );
  }
  return (
    <figure className="space-y-1.5">
      <ul className="space-y-1.5" aria-label="Sensor contributions">
        {contributions.map((c) => (
          <li
            key={c.sensor}
            className="grid grid-cols-[88px_1fr_40px] items-center gap-2 text-xs"
          >
            <span className="truncate text-muted-foreground">
              {SENSOR_LABEL[c.sensor] ?? c.sensor}
            </span>
            <span
              className="h-2 overflow-hidden rounded-full bg-secondary"
              aria-hidden
            >
              <span
                className="block h-full rounded-full"
                style={{
                  width: `${Math.max(2, c.share * 100)}%`,
                  backgroundColor: BAR_COLOR,
                }}
              />
            </span>
            <span className="text-right font-mono tabular-nums">
              {Math.round(c.share * 100)}%
            </span>
          </li>
        ))}
      </ul>
      {note && (
        <figcaption className="text-[10px] text-muted-foreground">
          SHAP values of the Isolation Forest: how much each sensor pushed this
          minute towards &ldquo;unusual&rdquo;. Association with the anomaly
          score, not the cause of the fault.
        </figcaption>
      )}
    </figure>
  );
}

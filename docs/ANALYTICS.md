# Analytics, energy intelligence and optimisation (milestone 9)

This document defines every figure on the **Analytics** page (`/analytics`), its CSV exports and
the printable report (`/analytics/report`), and lists what the figures can and cannot tell you.
The code is the source of truth. The definitions below match the docstrings and `ASSUMPTIONS`
lists in `services/api/app/analytics/`, which the API also returns with each response.

> **Data source.** In this repository every machine is driven by the built-in simulator. Each
> figure carries `data_source` (`measured`, `simulated` or `mixed`), and the UI labels simulated
> data wherever it appears. Nothing on these pages is a projected, estimated or realised saving.

## 1. Pipeline

```
machine_readings (raw, TimescaleDB hypertable)
   │  RollupJob every ANALYTICS_INTERVAL_S (60 s): readings received since the watermark
   │  (BRIN index on received_at) → recompute the 15-min buckets they fall in (idempotent upsert)
   ▼
machine_rollups (asset_id, bucket) — additive sums per 15 minutes
   │  every analytics query reads only this table (no raw-table scans)
   ▼
metrics.collect → energy / operations / insights / report / CSV
   │  RecommendationJob every RECOMMENDATION_INTERVAL_S (900 s): insights → recommendations
   ▼
analytics_recommendations (new → accepted → completed, or rejected)
```

### How a 15-minute bucket is built

1. The raw readings of one machine are **averaged per minute**. A machine reporting every second
   and one reporting every 30 seconds therefore each contribute one value per minute (mixed
   sampling rates).
2. **Duplicates**: `(asset_id, time)` is the readings primary key, so a redelivered message is
   stored once.
3. **Gaps are not filled.** A minute without readings contributes nothing. `minutes_reporting`
   and `power_minutes` record how much of the bucket had data.
4. Each minute's **state** is the most severe state any of its readings had.
5. A minute is **running** when its average speed is above zero or, for machines without a speed
   reading, its average power is above zero.

**Late or replayed data.** Readings carry `received_at` (the insert time). A refresh selects
readings received since the watermark and recomputes every bucket they touch from the raw
readings. Late readings with old timestamps therefore land in the correct historical bucket.

The watermark trails the newest `received_at` by a 2-minute safety margin, so rows committed
slightly out of order are still picked up. The next run re-rolls those recent buckets, which is
harmless because the upsert is idempotent.

**First run after migration.** The watermark starts empty, so the first refresh backfills every
stored reading. Expect it to take longer than later runs.

## 2. Formulas

All aggregates are additive sums, so machines, periods and sites combine exactly. Averages are
always ratios of sums, never averages of averages. Periods are aligned in the **site's time
zone**. When the selected sites are in different time zones, days, weeks and months are UTC
periods, and the scope carries a note saying so.

| Figure | Definition |
|---|---|
| Observed time | From the machine's first stored reading (or the range start, if later) to the range end (or the latest rollup refresh, if earlier). Time before a machine ever reported is not counted against it. |
| Uptime | Minutes with at least one reading. |
| Downtime | Observed − uptime: the machine was offline, stopped or not reporting. Without a production schedule, planned and unplanned stops can't be told apart. |
| Availability | Uptime ÷ observed time. |
| Utilisation (time) | Running minutes ÷ uptime. |
| Load | Mean `utilization_pct` the machine reports, over reporting minutes. |
| Time outside limits | Minutes in `warning` or `critical` state. |
| Energy (kWh) | Σ over minutes with a power reading of that minute's average kW ÷ 60. Each minute is assumed to draw its average reported power throughout. |
| Average power | Σ per-minute kW ÷ power minutes. |
| Peak power | The highest **1-minute average**, not an instantaneous maximum. |
| Coverage | Minutes with a power reading ÷ observed minutes. Low coverage means energy is understated: nothing is extrapolated. |
| kWh per running hour | Energy ÷ running hours. Compares machines while they are working. |
| Load profile | Average fleet power by local hour of day: energy in that clock hour across the range ÷ the number of times that hour occurs. |
| Peak hours | The individual clock hours with the most energy in the range. |
| Failure | An incident of **high or critical** severity opened in the range. |
| MTBF | Running hours ÷ failures. Shown only with ≥ 2 failures and ≥ 24 running hours; otherwise `null` with a note. |
| MTTR | Mean time from opening to resolving those incidents. Shown only with ≥ 2 resolved; otherwise `null` with a note. |
| Degradation trend | From the predictive-maintenance model's stored predictions: first and last value in range, least-squares slope per day and R². |
| Maintenance | Work orders created and completed in the range, open and overdue now, and mean repair hours (created → completed). |

Power is what the machine (or the simulator) reports. It is not a utility-meter reading, and no
tariff is applied, so **cost is not calculated**.

## 3. Insights (range vs. baseline)

The baseline is the `baseline_days` (default 14, range 7–90) immediately before the selected
range. Every rule needs a minimum amount of data in both windows. Machines without it are listed
under `skipped`, with the reason, rather than guessed about. Every insight carries its numbers and
a plain-language explanation.

| Kind | Flagged when | Notes |
|---|---|---|
| `energy_above_baseline` | Energy is ≥ 10 % above what the baseline predicts at the loads actually seen, **and** ≥ 60 % of buckets are above the line. High severity at ≥ 25 %. | A line `kW = a + b × load%` is fitted to the baseline buckets. If load barely varied in the baseline (σ < 1 %), the baseline mean is used instead. Needs ≥ 96 baseline buckets (1 day) and ≥ 8 in range. |
| `availability_drop` | Availability fell ≥ 10 points. | Needs ≥ 6 observed hours in each window. |
| `abnormal_state_increase` | Share of time in warning or critical rose ≥ 5 points, and by ≥ 30 minutes. | |
| `health_worsening` | Model degradation rose ≥ 0.05 with a consistent upward trend (R² ≥ 0.5, ≥ 6 predictions). | |
| `recurring_anomalies` | ≥ 3 anomaly episodes in the range, more than in the baseline. | |

**No duplicate alerts.** Insights never raise alerts. If an **open alert** from the milestone-7
alert engine already covers the condition, the insight links that alert and is marked
`already_alerted`.

| Insight | Covering alert rule |
|---|---|
| `health_worsening` | `FAILURE_RISK`, `HEALTH` |
| `recurring_anomalies` | `ANOMALY` |
| `abnormal_state_increase` | `THRESHOLD` |
| `availability_drop` | `OFFLINE` |

## 4. Recommendations

Recommendations turn insights into actions that people can accept, reject or complete.

- **One open recommendation per machine and condition.** Regenerating refreshes the evidence and
  `last_detected_at` instead of adding another.
- **Rejected** conditions are not recommended again for 7 days.
- **Avoids duplicating milestone 7.** Health and anomaly conditions are skipped when an open alert
  already covers them, or when a predictive-maintenance work order (`{tag}:wear`,
  `{tag}:failure_risk`, `{tag}:anomaly:*`) is open. `/maintenance/recommendations` already asks
  for those actions.
- **Priority** = severity weight × impact weight × confidence weight:
  - severity: info 1, warning 2, high 3, critical 4
  - impact: low 1, medium 2, high 3
  - confidence: low 0.5, medium 0.75, high 1
- **Impact** describes measured evidence, for example "312 kWh above the baseline over the
  analysed 7 days". It is never a projected saving.
- **Lifecycle:** new → accepted | rejected; accepted → completed | rejected. Any other
  transition returns 409.
  - Accepting can create a work order (needs `work_orders.manage`) with
    `recommendation_key = analytics:AR-{number}`.
  - When that work order is completed, the recommendation completes automatically.
- **Audit:** every change is audited — `recommendation.created`, `.accepted`, `.rejected`,
  `.completed`.
- **Permissions:** generating and changing status need `recommendations.manage` (site manager,
  maintenance engineer, org admin). Reading needs only site access.

## 5. Optimisation (baseline vs. optimised)

`POST /analytics/optimization` reuses the milestone-6 optimiser (the Simulation Lab's `_context`
and `_optimize`) for up to 12 machines. For each machine, the twin simulates the current
operating point, then searches for the point with the best weighted trade-off that meets the same
demand inside every warning limit.

- **Weights** (energy, health, efficiency, downtime risk) are normalised. All objectives are
  minimised.
- **Constraints:** same output demand; every simulated sensor inside its warning limit; load and
  speed inside the range the twin can simulate.
- **Everything on the optimised side is simulated.** Measured average power over the range is
  shown beside it as context, labelled as measured. It is not the optimiser's baseline, because
  the machine did not necessarily run at its current point all that time.
- **Nothing is sent to any machine.** Physical control is disabled, and a test asserts that no
  simulator command is issued.
- Needs `simulations.run` on every site involved.

## 6. Exports and the printable report

- `energy.csv`, `operations.csv`, `recommendations.csv` and `report.csv` are built from the same
  response objects the dashboard renders (already rounded), so CSV values equal on-screen values.
  A test checks this.
- `report.csv` is long-format: `section, level, period_start, period_end, site_code, machine_tag,
  metric, value`.
- **Spreadsheet formula injection:** text cells starting with `=`, `+`, `-`, `@`, tab or CR are
  prefixed with `'`.
- `/analytics/report` is a light, print-ready page (browser **Print → Save as PDF**). It uses the
  same filters and the same `GET /analytics/report` payload as the dashboard's figures.

## 7. Limits, performance and access

- **Range:**
  - ≤ 366 days, at least one 15-minute bucket.
  - Hourly periods only for ranges ≤ 31 days.
  - Default range: the last 7 days.
  - `granularity=auto` picks hour, day, week or month from the length.
  - Out-of-range requests return 422.
- **Paging:** `GET /analytics/operations` pages its machine table (`limit` 1–500, `offset`), and
  `GET /analytics/recommendations` uses the standard `{items, total, limit, offset}` page.
- **Indexes:**
  - the `machine_rollups` primary key `(asset_id, bucket)` and an index on `bucket`;
  - a BRIN index on `machine_readings.received_at` for the incremental refresh;
  - `(status, priority)` and `asset_id` indexes on `analytics_recommendations`;
  - a partial unique index enforcing one open recommendation per `(asset_id, dedup_key)`.
- **Access:**
  - Every request resolves its machines through the caller's sites (`scope.resolve`).
  - A site or machine outside your sites (or another organization's) returns 404. A missing
    permission returns 403, as in milestone 8.
  - Archived sites are excluded unless `include_archived=true`.
  - Background jobs scope per site.

## 8. Known limitations

- **Downtime ≠ breakdown.** Without a production schedule, a planned stop, a network outage and a
  failure all appear as downtime. Recommendations for an availability drop say so and ask people
  to confirm before opening an incident.
- **Energy is reported power, not metered energy.** Gaps lower the total, and coverage shows by
  how much. No tariff means no cost figures.
- **Baselines need history.** A new machine is skipped until it has a day of baseline data.
  `skipped` lists the reason.
- **MTBF and MTTR stay empty** until there are enough failures and repairs. This is deliberate,
  not a bug.
- **Small fleets give few comparisons.** The demo fleet is 10 simulated machines on one site.
- **Optimisation is simulation only.** It is only as good as the milestone-6 twin. Results are
  recommendations to consider, never applied automatically.

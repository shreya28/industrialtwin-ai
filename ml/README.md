# Predictive maintenance (ML)

Trains and serves the models behind **AI Insights**: per machine, a temperature and
vibration forecast for the next hour, an estimate of wear (degradation), a failure-risk
score for the next 24 h and, for machines that are wearing out, remaining useful life (RUL).

> **Read this first.** All training and evaluation data is **synthetic**: it comes from this
> project's simulator. The metrics below show that the pipeline works and how the models
> compare on that simulator. They are **not** evidence of accuracy on real industrial
> equipment, which has not been tested. Real deployment would need real failure history
> and validation against it.

## Contents

- [How it fits together](#how-it-fits-together)
- [Dataset](#dataset)
- [Labels](#labels)
- [Features](#features)
- [Leakage controls](#leakage-controls)
- [Models and selection](#models-and-selection)
- [Results](#results)
- [Serving](#serving)
- [Limitations](#limitations)
- [Running it](#running-it)

## How it fits together

```
simulator historian ──MQTT──▶ API ingest ──▶ PostgreSQL machine_readings
                                                   │
                         python -m industrialtwin_ml.train   (reads history)
                                                   │
                       models/<version>/bundle.joblib, metrics.json, MODEL_CARD.md
                                                   │
               API PredictionService (every 60 s) ─┴─▶ machine_predictions ─▶ REST + WebSocket
```

Training reads the same table the live system writes. Nothing is loaded from CSV files
or generated inside the training code.

## Dataset

A digital twin has no failure history of its own, and live simulator data rarely reaches
failure. So `services/simulator/industrialtwin_sim/historian.py` replays **machine
lives**, each from a fresh or recently serviced state until failure or until the
observation ends. Each life is published through the real MQTT → API → database path:

- **Life kinds:** gradual degradation (45 %), bearing wear (20 %), healthy (35 %). Intensity is
  log-uniform, so some machines fail within hours and others take days.
- **Starting health:** uniform 0.85–1.0. Degradation begins 2–24 h into the life.
- **Disturbances:** healthy lives get 0–3 transient disturbances, and some lives have
  communication gaps of 5–20 min.
- **Failure and maintenance:** a life ends in failure when simulator health falls to
  `FAILURE_HEALTH = 0.35`. The machine then stops reporting for 1–3 h (maintenance)
  before the next life starts.
- **Reproducibility:** generation is seeded (`--seed`).

The machine lives are found again from the stored readings alone: a reporting gap of
≥ 45 min starts a new life.

The model card records the dataset actually used (machines, readings, time range, lives
per split and a fingerprint).

## Labels

Labels come from the simulator's ground-truth health (`sim_health`). That column is used
**only** to build labels and is never a feature.

| Task | Label | Notes |
|---|---|---|
| `forecast_temperature`, `forecast_vibration` | Value 15, 30 and 60 min ahead | One model per metric. The horizon is a feature. |
| `degradation` | `1 − health` | Failure at ≈ 0.65 |
| `failure_risk` | Fails within the next 24 h | Lives that never failed are **censored**: their last 24 h are unknown, not "no failure". |
| `rul` | Hours to failure, capped at 72 h | Failing lives only (piecewise-linear RUL) |

## Features

Readings are averaged per minute, then **normalised by each machine's own operating
limits**, so one model serves every machine and every machine type:

- **High-limited metrics** (temperature, vibration, current, power): the warning limit maps
  to 2/3 and the alarm limit to 1.
- **Two-sided metrics** (pressure, rpm): the position between the low and high warning limits.
- **Missing limits:** a metric with no limits stays missing. Nothing is invented.

All features look **backwards only**. Per metric:

- **Latest value:** `last`. Gaps of up to 5 minutes are forward-filled; longer gaps stay missing.
- **Recent levels:** mean and standard deviation over 15 and 60 min, plus min and max over 60 min.
- **Short trend:** least-squares slope and change over 60 min.
- **Data quality:** the fraction of the last 60 min with no data.
- **Long trend:** mean and slope over up to 6 h. Slow degradation can't be seen in an hour
  of noisy data, and adding these lifted RUL R² from ≈ 0.2 to 0.25–0.38 on test.

The machine type is one-hot encoded. Rows need at least 30 min of history.
`validate_features` rejects missing columns, non-numeric or infinite values, and
values implausibly far outside the limit scale.

## Leakage controls

- **Split by whole life, in time order, per machine:** each machine's most recent lives are
  the **test** set (25 %), the life before them is **validation**, and the rest is **training**.
  No life is ever in two sets, and every test life is later than every training life of
  that machine.
- **Backward-only features:** a test edits future values and checks that past features don't
  change (`test_features_never_look_ahead`).
- **No ground truth in features:** simulator health, scenario and machine state are never
  features (`test_no_ground_truth_or_state_in_features`).
- **Imputation fitted on training rows only:** imputation is the first step of every
  model pipeline.
- **Thinned rows:** training rows are sampled every 5 min. Neighbouring minutes are almost
  identical and would otherwise inflate the effective sample size.
- **Grouped cross-validation:** CV folds never split a life
  (`test_cross_validation_folds_never_split_a_life`).

## Models and selection

The three candidate algorithms are Random Forest, XGBoost and Gradient Boosting
(scikit-learn `HistGradientBoosting`), each in its own pipeline (imputer → model). Every
task also has simple baselines:

- **Regression baselines:** the training mean, a ridge regression, and for forecasts
  "no change" (persistence).
- **Classification baselines:** the base rate, and a logistic regression.

How the model for each task is chosen:

- **Regression:** fit on train, select by validation MAE, refit the winner on train +
  validation, and report on test. Forecast bands are the 10th and 90th percentiles of the
  validation residuals.
- **Failure risk:** the validation split (one life per machine) is too small and too skewed
  to calibrate a threshold. **All** of its lives failed, so max-F1 picked a threshold of
  ≈ 0 ("flag everything"). Model and threshold are therefore chosen by **5-fold
  cross-validation grouped by life** over train + validation:
  - **Model:** ranked by ROC-AUC.
  - **"High" threshold:** maximises TPR − FPR (Youden's J). Unlike F1, this doesn't depend
    on how common failures are in the tuning data.
  - **"Elevated" threshold:** the score that caught 90 % of failures out of fold.

  Every candidate is then refit on train + validation and evaluated on test.
- **Scores, not probabilities:** class weights are balanced, so failure-risk outputs are
  ranking scores. The interface says "risk score", never "% chance".

## Results

<!-- RESULTS:BEGIN -->
Bundle `20261129T111448Z`, trained with `--seed 42` on 200,266 readings from 10
machines and 71 machine lives. Train 41 (30 failed),
validation 10 (10 failed), test 20
(4 failed). These are **held-out test lives** of **synthetic** data. The full tables,
including validation metrics, are in the bundle's `MODEL_CARD.md` and `metrics.json`.

**Temperature forecast** (15/30/60 min, °C):

| Model | MAE (°C) | RMSE (°C) | R² |
|---|---|---|---|
| Random Forest | 1.710 | 2.690 | 0.566 |
| XGBoost **(selected)** | 1.708 | 2.692 | 0.566 |
| Gradient Boosting | 1.690 | 2.677 | 0.570 |
| Baseline: no change | 2.115 | 3.306 | 0.345 |
| Baseline: ridge | 1.750 | 2.780 | 0.537 |
| Baseline: mean | 3.307 | 4.372 | -0.146 |

**Vibration forecast** (15/30/60 min, mm/s):

| Model | MAE (mm/s) | RMSE (mm/s) | R² |
|---|---|---|---|
| Random Forest **(selected)** | 0.120 | 0.164 | 0.869 |
| XGBoost | 0.118 | 0.162 | 0.874 |
| Gradient Boosting | 0.118 | 0.162 | 0.873 |
| Baseline: no change | 0.155 | 0.212 | 0.779 |
| Baseline: ridge | 0.123 | 0.171 | 0.864 |
| Baseline: mean | 0.410 | 0.508 | -0.189 |

**Degradation** (1 − health, 0–1):

| Model | MAE (0–1) | RMSE (0–1) | R² |
|---|---|---|---|
| Random Forest | 0.011 | 0.015 | 0.989 |
| XGBoost | 0.010 | 0.014 | 0.990 |
| Gradient Boosting **(selected)** | 0.010 | 0.014 | 0.990 |
| Baseline: ridge | 0.026 | 0.041 | 0.910 |
| Baseline: mean | 0.120 | 0.145 | -0.111 |

**Remaining useful life** (hours, capped at 72):

| Model | MAE (h) | RMSE (h) | R² |
|---|---|---|---|
| Random Forest | 5.743 | 7.911 | 0.331 |
| XGBoost **(selected)** | 5.726 | 7.850 | 0.342 |
| Gradient Boosting | 5.672 | 7.627 | 0.379 |
| Baseline: ridge | 7.623 | 9.120 | 0.112 |
| Baseline: mean | 8.268 | 9.687 | -0.003 |

**Failure within 24 h** ("high" threshold, test positive rate 0.28):

| Model | Precision | Recall | F1 | ROC-AUC |
|---|---|---|---|---|
| Random Forest | 0.777 | 0.641 | 0.702 | 0.856 |
| XGBoost | 0.935 | 0.617 | 0.744 | 0.882 |
| Gradient Boosting **(selected)** | 0.899 | 0.508 | 0.649 | 0.862 |
| Baseline: base rate | 0.000 | 0.000 | 0.000 | 0.500 |
| Baseline: logistic | 0.853 | 0.758 | 0.803 | 0.867 |

The "elevated" level (threshold 0.9967, out-of-fold false-alarm budget 20 %) caught
69% of failure periods on the test lives, with precision 75% and a
false-positive rate of 9%.

**Reading these numbers**

- **Forecasts:** every model beats "no change" and the mean. A ridge regression comes close,
  so most of the signal here is linear.
- **Degradation:** this is near-perfect only because the simulator ties sensor levels
  directly to health. Don't expect this on real machines.
- **RUL:** the trees cut the mean baseline's error by about 30 % but explain little variance.
  Treat RUL as a rough horizon.
- **Failure risk:** only 4 test lives fail, so these figures are noisy. XGBoost scored
  best on test, but selection used cross-validated ROC-AUC, never the test set. The plain
  logistic baseline is about as good.
- **Live check, no fault:** on the running simulator (ten machines, no fault active) every
  machine was "low" risk, and the degradation estimates were within ±0.02 of the simulator's
  ground truth.
- **Live check, injected fault:** a degradation fault was injected on PMP-101 (intensity 3,
  real time). Over 27 min, true degradation rose from 0.069 to 0.250:
  - **Risk score:** rose steadily from 0.17 to 0.985, while the rule-based state stayed
    "normal" throughout.
  - **Risk level:** stayed "low", because the "elevated" threshold is 0.9967.
  - **Degradation estimate:** lagged, reaching only 0.090.
  - **Confidence:** stayed "high"; the out-of-range check did not trip.

  This fault progresses far faster than any training life, so it is outside the training
  data. The model sees the direction but not the speed, and the confidence check missed it.
<!-- RESULTS:END -->

## Serving

`Predictor.load()` refuses a bundle with a different schema, different feature columns or
missing tasks. The API's `PredictionService` handles inference:

- **Loading:** it reloads the bundle when `MODEL_DIR/LATEST` changes.
- **Schedule:** every `PREDICTION_INTERVAL_S` (60 s) it reads each machine's recent raw
  readings. That's at least the history the longest features were trained on (6 h + margin).
- **Inference:** it runs in a worker thread, so the event loop serving HTTP, WebSockets and
  MQTT is never blocked.
- **Output:** each result is stored in `machine_predictions` (history) and broadcast on the
  live WebSocket.
- **Skipped machines:** no prediction is made for a machine with less than 30 min of
  current life, or whose last reading is more than 10 min old.
- **Confidence:** each prediction reports data completeness and the share of features
  outside the training range, combined into high / medium / low confidence.
- **RUL display:** RUL is reported only when failure risk is elevated or high. The RUL model
  is trained on failing lives only, so it always answers with some finite life; for a worn
  but stable machine, that would be an invented number.

Endpoints: `GET /api/v1/models/current`, `POST /api/v1/predictions/run`,
`GET /api/v1/predictions/latest`, `GET /api/v1/machines/{id}/predictions`,
`GET /api/v1/machines/{id}/health`, `GET /api/v1/machines/{id}/failure-risk`.

## Limitations

- **Synthetic data only.** The simulator's physics, noise and failure modes are simple, and
  the models learn them. Real equipment has more failure modes, sensor drift, maintenance
  that isn't a clean reset, and operating changes. Nothing here is validated on it.
- **Degradation is easy here.** It scores R² ≈ 0.99 because the simulator ties sensor levels
  closely to health. Expect much less on real machines.
- **Small test set.** Failure risk and RUL are evaluated on few failing lives (see the model
  card), so these metrics have wide uncertainty. No confidence intervals are reported.
- **Weak RUL.** RUL is the weakest task (R² ≈ 0.25–0.38 on test). Treat it as a rough horizon.
- **Strong baseline.** The logistic baseline is competitive on failure risk. On this data a
  linear model ranks risk about as well as the tree ensembles.
- **Uncalibrated scores.** Failure-risk scores rank machines but are not probabilities.
- **Fast faults.** Faults much faster than those in training are detected late (see the
  live check above), and the confidence signal does not flag them as unfamiliar.
- **One unit per metric.** Forecasts use the per-minute mean, not raw 1 Hz values.

## Running it

```bash
cd ml
python -m venv .venv && . .venv/bin/activate
pip install --config-settings editable_mode=compat -e ../libs/python/industrialtwin-common -e ".[dev]"
pytest
```

The test suite needs no database: it uses `industrialtwin_ml.synthetic` histories.

Generate history (the API must be running and ingesting), then train:

```bash
# from services/simulator, with the simulator's venv
python -m industrialtwin_sim.historian --lives 6 --seed 42
# from ml/
python -m industrialtwin_ml.train --database-url "postgresql+psycopg://USER:PASSWORD@localhost:5432/DB" \
  --factory PLANT-A --out artifacts --seed 42
```

Point the API at the output with `MODEL_DIR=../../ml/artifacts` (the default). With
Docker: `docker compose --profile ml run --rm historian`, then
`docker compose --profile ml run --rm trainer`.

**macOS:** XGBoost needs the OpenMP runtime (`brew install libomp`). Without it, set
`DYLD_FALLBACK_LIBRARY_PATH` to scikit-learn's bundled copy:

```bash
export DYLD_FALLBACK_LIBRARY_PATH=$(python -c "import sklearn,os;print(os.path.join(os.path.dirname(sklearn.__file__),'.dylibs'))")
```

Linux images install `libgomp1` (see `services/api/Dockerfile`).

---

# Milestone 5 — anomaly detection, drift and adaptive learning

The anomaly / novelty / drift layer is trained in the same run as the M4 models, on the
**same life split**, and is saved in the same bundle (`schema` 4). Inference still accepts
M4 bundles (`schema` 3); then the anomaly endpoints report that no layer is loaded.

## Why: the M4 fast-fault investigation

In M4, a degradation fault injected on PMP-101 (intensity 3, real time) did not reach the
"elevated" failure-risk level within 27 minutes. The degradation estimate rose only from
0.054 to 0.093 while the true value went from 0.064 to 0.251. Replaying the stored
readings (`2026-11-29 11:14–11:42 UTC`) showed four things:

- **Out of the training range.** The fault removed about 0.8 health per hour. Across the
  training lives, the largest drop per hour had a median of 0.05, a 95th percentile of 0.24
  and a maximum of 0.29. So the fault was about 3× faster than anything in training.
- **The confidence check was blind.** M4's per-feature range check found only 0–3 of the
  ~150 features outside their training 1–99 % range at any minute, so confidence stayed "high".
- **Limited observability.** On the limit-normalised scale (warning = 0.67), vibration only
  rose from 0.33 to 0.41, mostly in the last minutes. Temperature moved between 0.11 and 0.21,
  following load. Current and power were dominated by load swings. The simulator's vibration
  grows with (1 − health)^1.5 and its friction heat passes through thermal inertia, so the
  sensors lag the true health.
- **The degradation model** learned the slow-life relationship, where sensor levels have
  time to settle. In a fast fault they trail health.

The conclusions:

1. Part of the miss is physical. Early in such a fault, the evidence is small compared with
   normal load-driven variation, and no honest model can report 0.25 wear from it.
2. The other part is detectable unusualness. M5 compares readings with *normal at the
   current load*, multivariately, and labels the situation, without changing any
   prediction score.

## Method

**Normal-behaviour model, per machine type** (`anomaly.py`):

- **Load conditioning.** A linear model per sensor predicts the normal level from the
  operating point (utilisation, speed, and their interaction).
- **Detector inputs.** The standardised residuals (actual minus expected) and the 15-minute
  variability of temperature, vibration, pressure, current and power: ten correlated features.
- **Detectors.** Isolation Forest; robust Mahalanobis distance (Minimum Covariance
  Determinant), which uses the covariance between sensors; and an autoencoder (MLP 10-16-4-16-10).
- **Thresholds.** The 99th (warning) and 99.9th (critical) percentile of each detector's
  score on held-out *normal* minutes from the validation lives. A minute is anomalous only
  when **2 of 3** detectors agree.
- **Training data.** Only normal minutes: no fault now or in the previous 15 minutes, and
  ground-truth health ≥ 0.9. Ground truth selects data and labels; it is never an input.
  A test checks that detector inputs ignore the future and contain no ground truth.
- **Category.** The anomaly is named after its top contributing sensor: abnormal vibration,
  thermal, pressure, power consumption, or combined mechanical + electrical (vibration and
  current/power each ≥ 25 %).

**Explanations (SHAP).** Tree SHAP values of the Isolation Forest, summed per sensor and
normalised to shares. These are contributions to the *anomaly score*: association, not cause.

**Known versus unseen** (`novelty.py`):

- **Fault library.** For each machine type, the detected minutes of each training fault,
  including stable wear, are stored as unit-length deviation vectors (the *pattern*: which
  sensors move, in which direction).
- **Prototypes.** k-means groups each fault into up to 4 prototypes. Each has a radius
  covering 95 % of its minutes, with a minimum chord of 0.3 (about 17°).
- **Matching.** An anomaly inside some prototype is a *known fault*; inside none, an
  *unseen pattern*, which raises an investigation alert.
- **Distribution guard.** Isolation Forest plus shrunk-covariance Mahalanobis on the M4
  features (PCA 20) flags minutes where the M4 predictions are outside their training data.
- **Status.** *known operating*, *known fault*, *unseen pattern* or *uncertain* (too little
  data, or outside the training distribution). An investigation alert is raised for unseen
  patterns, and for uncertainty caused by being outside the distribution. **The M4 scores
  are never changed**, and a test checks this.

**Drift** (`drift.py`):

- **What is compared.** Each machine is compared with **its own normal operation** in its
  training lives; the machine type is used for machines that were not in training.
  - **Sensor behaviour:** the *load-conditioned residuals* (reading minus normal at this
    load), so a different phase of the load cycle is not counted as drift.
  - **Operating profile:** raw load, speed and power.
- **Only normal minutes.** At run time, only minutes the detectors judge normal are compared.
  Wear and faults are anomalies, not drift; drift means normal behaviour itself has changed.
- **Tests.** PSI against training quantile bins, plus a two-sample Kolmogorov–Smirnov test
  (Bonferroni-corrected) against a stored reference sample. The KS test uses every 10th
  minute, because minute data is strongly autocorrelated and the test assumes independent
  samples. Drift is reported only when PSI ≥ 0.1 **and** KS p < 0.01, with one event per
  machine and kind per check.
- **Why this design.** Two earlier designs were tested and replaced. A fleet-pooled
  reference, and a reference of all training rows (wear included), each made healthy
  machines look drifted, with PSI above 3.
- **Online changes:** ADWIN (variance bound, Bifet & Gavaldà 2007) on three streams: the
  15-minute temperature-forecast error, the anomaly score, and — **in simulation only, where
  ground truth exists** — the error of the degradation estimate (concept drift).

**Adaptive learning** (`registry.py`, `adapt.py`):

- **Registry.** `MODEL_DIR/registry.json` records each version's status and gate report,
  plus the promotion history. `LATEST` still names the served model, so M4 deployments keep
  working, and an existing `LATEST` is adopted as the champion.
- **First model.** `industrialtwin-train` makes the first model the champion. After that it
  produces *candidates*, which are never served automatically.
- **Evaluation.** A candidate is compared with the champion on lives **neither has seen**:
  candidate test lives that start after the champion's data ended.
- **Gates** (all required):
  - new-data validation (enough lives, valid features, completeness, newer data);
  - at least 3 new lives, at least 1 of them failed;
  - MAE no more than 5 % worse than the champion's for each regression task;
  - failure-risk ROC-AUC within 0.02 of the champion's, and at least 0.70;
  - beats the mean baselines;
  - anomaly false-alarm rate ≤ 2 %.
- **Actions.** `industrialtwin-models promote` re-checks the stored gate report and refuses
  otherwise. `rollback` returns to the champion that the current one replaced. The same
  actions are exposed in the API.

## Results (real simulator history, held-out test lives, synthetic)

Bundle trained on 283,965 readings, 71 lives (test 20). The ensemble, compared with the
rule-based limit check as the baseline:

| method | false-positive rate (normal minutes) | fault episodes detected | median delay (min) |
|---|---|---|---|
| Isolation Forest | 0.98 % | 9 / 13 | 4 |
| Mahalanobis (MCD) | 2.83 % | 12 / 13 | 2 |
| Autoencoder | 3.70 % | 12 / 13 | 3.5 |
| **Ensemble (2 of 3)** | **2.01 %** | **12 / 13** | **3.5** |
| Limit rule (baseline) | 0 % | 11 / 13 | 7.5 |

Known versus unseen, leave one fault type out of the library, measured on test anomalies:

| fault | called known when in training | called unseen when held out |
|---|---|---|
| bearing wear | 99.6 % | 1.0 % |
| degradation | 99.5 % | 0.5 % |
| power surge | 100 % | 61.5 % (26 minutes) |
| stable wear | 61.5 % | 65.2 % |

Overheating and pressure drop could not be measured: no machine type had them both in
training and in test.

**The fast fault, replayed with this bundle.** No change until 11:32. At 11:36 (true
degradation 0.19): *warning*, known fault pattern, top contributors vibration 50 % and
temperature 22 %. At 11:40: *critical*. M4 alone reported "low risk, high confidence"
throughout. The distribution guard did **not** fire.

**Gated adaptation, on real data.** A full M5 candidate, trained on the stored history,
was evaluated against the adopted M4 champion:

- It passed data validation and beat every mean baseline.
- It was **rejected** at `enough_new_evidence`: no complete machine life had been recorded
  since the champion's data ended, so there were 0 lives unseen by both models.
- `LATEST` stayed on the champion. Promoting the rejected version and rolling back without a
  previous champion were both refused by the CLI.

**A gap between training and serving data, found by the drift monitor.** On the live
stack, 6 of 10 machines showed major residual drift against their own normal training
operation. The cause is in the data, not the monitor:

- **Sampling rate.** The historian that produced the training history writes **1 reading
  per minute**; live machines report about **59 per minute**, averaged per minute.
- **Effect.** Live minute means are about 9× less noisy (FAN-402 vibration residual: sd
  0.0011 live vs 0.0101 in training) and slightly offset.
- **Scope.** Every noise-related feature, in M4 as well as M5, sees a narrower distribution
  in service than in training.
- **Fix (not made here; it is a data-pipeline decision).** Either make the historian emit
  the live sampling rate, or resample live data to one reading per minute.

## M5 limitations (read before relying on it)

- **Ensemble false alarms.** The 2.0 % rate is per minute, so a healthy machine still raises
  an occasional warning episode. It sits just above the 2 % promotion gate, so a candidate
  with this rate would be refused.
- **Similar faults cannot be told apart.** Bearing wear and degradation move the same sensors,
  so either one covers the other: with one held out, it is called "unseen" only 0.5–1 % of the
  time. "Unseen" means *unlike every known pattern*.
- **Worn gearboxes raise false alerts.** GBX-501/502, worn but stable (health ≈ 0.85), are
  flagged "unseen" even though the gearbox library has 162 stable-wear minutes. Their live
  deviation pattern differs from those minutes, and the cause has not been established.
  Fans have no stable-wear minutes at all.
- **The fast fault.** It is detected about 22 minutes in, as a *known* degradation pattern.
  Its speed was not flagged as out of distribution. A trend-only guard (MCD on slope and
  delta features) was tested and rejected: the fault's distance was 7.5–13 against a
  threshold of 58, because training transients have steeper slopes, and it flagged 2–8 % of
  live minutes on three healthy machines.
- **Tuned on synthetic data.** The prototype radius floor and the 2-of-3 vote were set on
  synthetic data. The evaluations above show their effect; they are not universal settings.
- **Drift is for subtle changes.** On this simulator the detectors are sensitive: a 1.5 °C
  temperature offset already makes about 97 % of minutes anomalous. Such a change surfaces
  as anomaly episodes and as an ADWIN sensor-behaviour change. The PSI/KS check only covers
  shifts too small to flag minute by minute, plus operating-profile changes.
- **Short windows can mislead.** A 6-hour window shorter than the plant's own operating
  cycle can still make PSI noisy. That is why it is paired with a thinned KS test.
- **Concept drift needs labels.** That monitor exists only where ground truth does, i.e. in
  simulation. On real equipment, prediction-error drift (the forecasts) is the available signal.
- **Not causal.** SHAP shares and residuals describe *what is unusual*, not *why*.

## Running it

```bash
industrialtwin-models --models artifacts status
industrialtwin-models --models artifacts candidate --database-url "postgresql+psycopg://..." --trigger "drift: ..."
industrialtwin-models --models artifacts promote <version> --reason "..."   # refused unless gates passed
industrialtwin-models --models artifacts rollback --reason "..."
```

In Docker, prefix these with `docker compose --profile ml run --rm trainer`.

---

# Sensor-frequency alignment (between milestones 5 and 6)

The M5 drift monitor found a mismatch between training and serving data. Training history
holds **one reading per minute** (the historian). Live machines send about **59 per
minute**, and inference used each minute's **mean**, which is about 9× less noisy than a
single reading.

## Two processing paths

```
raw readings (machine_readings, every message kept, ~1 Hz live / 1 per min historian)
        │
        ▼  minute_aggregates(asset, since, until)   ← one definition, used by training AND inference
one row per complete UTC minute [t, t+60 s)
        │
        ├─► model path: <metric> = last reading of the minute
        │       → M4 forecasts / degradation / risk / RUL, M5 detectors, drift checks
        │
        └─► high-frequency path: <metric>__min / __max (also __mean, __std, __roc)
                → rapid transients inside a minute, vs the machine's own baseline (highfreq.py)
```

**Model path.**

- **Input.** One value per metric per minute: the minute's last reading. That is a single
  sample whether the minute held 1 reading or 59, so live inputs have the same statistics as
  the training history.
- **Why not the mean.** A mean of 59 readings is much quieter than one reading. Feeding means
  to models trained on single readings was the skew.

**High-frequency path.**

- **Statistics.** Every raw reading still counts: each minute keeps its min, max, mean,
  sample std and within-minute rate of change.
- **Detection.** A sensor's within-minute range (limit scale) is compared with median +
  6 × robust SD of the same machine's earlier minutes in the window. The minutes being
  judged are never part of their own baseline.
- **Effect.** A 15-second pressure dip leaves the minute value untouched and moves the mean
  by under 12 %, but the minimum keeps it, so it is flagged (tested).
- **Activation.** The path needs minutes with ≥ 10 raw readings and an hour of them, so it is
  inactive on historian data and needs no training.
- **Assessment.** It raises the anomaly severity, adds a reason, and, when the minute-level
  models saw nothing, names the anomaly *rapid transient* and marks it *uncertain*. It never
  changes a prediction (tested).

## Alignment and schema

- **One definition, two implementations.** The PostgreSQL function `minute_aggregates`
  (migration 0005) is used by the training loader and by live inference. Its pandas twin
  `minutes.aggregate_minutes` handles data that is not in the database, and a database
  test checks that the two agree on irregular, gappy data.
- **Buckets.** A minute is [t, t + 60 s) in UTC. Input in any time zone is converted, and no
  reading is counted twice.
- **Complete minutes only.** The minute in progress is excluded: it would be aggregated
  from fewer readings than its training counterparts. `since` is floored to its minute.
- **No look-ahead.** Changing readings after a minute boundary changes no aggregate or
  feature before it (tested).
- **Schema checks.** New bundles record their input definition (`config.input`:
  aggregation schema 1) and inference refuses a different one. M4/M5 bundles predate the
  key; they were trained on one reading per minute, i.e. the same definition, which the
  compatibility evaluation below confirms on live data.
- **Within-minute statistics.** These are computed for every minute, but they carry
  information only when the history is sub-minute. Historian history at one reading per
  minute gives mean = min = max and no std. A model that should use them needs sub-minute
  training history: `python -m industrialtwin_sim.historian --step-s 1`. The existing models
  do not use them.

## Compatibility of the existing models

<!-- COMPAT:BEGIN -->
Evaluated on 2026-12-01 against the local development database (synthetic data from this
project's simulator; ~5 hours of live 1 Hz data per machine). No production model was
retrained or modified.

**Training inputs are unchanged.** In all 845,196 one-reading historian minutes, the last
reading equals the minute mean, so existing bundles were trained on exactly the new
definition. Only the *live* input changes: from the minute mean to the last reading.

**Healthy live minutes, old vs new input** (no injected scenario; counts weighted by minutes):

| Model | Measure | Training history | Live, old (mean) | Live, new (last) |
|---|---|---|---|---|
| Deployed M4 bundle `20261129T124142Z` | features outside training range | 1.6 % | 5.9 % | 2.0 % |
| | failure risk "elevated" or higher | 12.6 % | 8.2 % | 6.8 % |
| | mean degradation | 0.084 | 0.127 | 0.131 |
| M5 anomaly layer (scratch bundle `20261201T055246Z`, trained only for this check) | warning-or-worse, health ≥ 0.9 (1,640 live minutes) | 1.6 % | 13.4 % | 2.8 % |
| | warning-or-worse, any health (3,182 live minutes) | 2.3 % | 37.2 % | 21.0 % |

**Decision: no retraining needed.** Existing bundles stay compatible (they carry no
`aggregation_schema` key and are accepted), and the new input brings live data closer to
training on every aggregate measure above.

Caveats, measured but not resolved:
- The "any health" rate stays high because CMP-302, PMP-102 and GBX-502 run worn (health
  < 0.9) in the live period. They flag under both inputs, which is consistent with wear but
  not separately validated.
- Per machine the change is not uniformly better: PMP-101 goes 4.5 % → 9.7 % and FAN-402
  0.6 % → 5.6 % (all health), while GBX-501 goes 59 % → 0.9 %.
- CMP-301's standardised residual spread is ~4x training under both inputs, so that gap is
  not caused by aggregation. Cause not established.
- The high-frequency path could not be checked on a recorded fault: the only sub-minute live
  fault (PMP-101 `pressure_drop`, 6 s) happened before 60 baseline minutes existed. It ran
  on 20 live machine-cycles without raising a flag; detection is covered by the synthetic
  tests.

- Read-only replay of the API's inference path on the 11-29 live data: FAN-402 was
  assessed `unseen_pattern` (warning) at 14:09 with no injected fault — a false alarm.

Reproduce: train a candidate into a scratch directory (`industrialtwin-train --out <dir>`)
and score healthy minutes from `minute_aggregates` with `last` vs `__mean` as the model input.
<!-- COMPAT:END -->


# Milestone 6 — digital-twin simulation and optimisation

> **Read this first.** The twin is the simulator's own physics model
> (`industrialtwin_common.physics.MachineModel`) with each machine's nameplate data. It is the
> same model that generates this project's synthetic telemetry, so every result here says
> what that model predicts. None of it has been compared with a real machine, and no result
> is a field improvement. Physical machine control is disabled: nothing in `twin/` or the
> API's simulation routes sends anything to the simulator or to MQTT.

## What-if simulation (`twin/whatif.py`, `twin/lab.py`)

An operating point is a load target (20–100 %), a VFD speed setpoint (55–100 % of rated,
VFD machines only) and an optional ambient temperature. `simulate()` runs the twin minute by
minute from a steady state. A what-if runs the current and the modified point from the same
start with the same random seed (common random numbers), so the difference between the two
runs comes from the parameters, not from noise. An abnormal condition (degradation, bearing
wear, overheating, pressure drop, power surge) can be applied to the modified run or both.
The failure-risk and anomaly models from milestones 4–5 can score both runs ("model outlook").

## Objectives and constraints (`twin/outcomes.py`, `twin/optimize.py`)

All four objectives are minimised:

| Objective | Measure |
|---|---|
| Energy | mean electrical power (kW) |
| Machine health | health-stress index: temperature (Montsinger 10 °C rule) and vibration², 1.0 = rated load. It ranks operating points; it is not a life prediction. |
| Operational efficiency | energy per unit of output |
| Downtime risk | alarm-limit proximity (0 = comfortable, 1 = at an alarm limit) by default; optionally the failure-risk model (below) |

Constraints: deliver the demanded output (checked against the analytic steady-state output)
and stay inside every warning limit for the whole simulated run.

The optimiser simulates a grid of allowed points, keeps the feasible ones, takes the Pareto
front, scores it with the user's weights, runs the failure-risk model on the leading points
and the current point, and recommends the best one only if it differs from the current point
and improves the weighted score by at least 1 %. Otherwise it recommends keeping the
current point. The decision variables follow the drive: centrifugal machines on a VFD vary
speed only (affinity laws), fixed-speed machines vary load, other VFD machines vary both.

**The failure-risk model is not trusted outside its training range.** The model was trained
on the simulator's normal operation, where speed follows the drive curve. Off-curve speed
and load combinations are new to it. In live testing on CMP-302 it scored the current point
1.00 and a low-speed, high-load point 0.04, and the first version of the optimiser reported
that as "downtime risk 94.6 % lower". That number came from extrapolation, not evidence. Now,
if more than 5 % of any finalist's model inputs are outside the 1–99 % training range, all
finalists are scored by alarm proximity instead, and the recommendation says why.

**Why the model is opt-in.** Measured on the dev stack (10 machines, the twin run at each
machine's current point): the model's inputs were in range for most machines, but its scores
disagreed with its own live scores for the same machine (CMP-301 0.98 on the twin vs 0.09
live; PMP-102 0.14 vs 0.98), and the live score itself moved between readings (CMP-302 0.69
then 1.00 within an hour). A term that noisy would decide the ranking on its own, so
recommendations and the optimiser use alarm proximity unless the user ticks "score downtime
risk with the failure-risk model" in the lab (API: `use_model: true`).

## Recommendations (`twin/recommend.py`)

Each recommendation lists concrete actions (for example "Increase load from 40 % to 60 %",
"Set the VFD speed to 55 % of rated"), the reasons with every simulated change in each
objective (including objectives that get worse), the expected values before and after, and
where the downtime risk came from. Every recommendation carries `simulated: true`.

## Reinforcement-learning control (`twin/control.py`, `twin/rl.py`)

- **Task:** an 8-hour shift with a random demand profile (segments of 30–120 min), one
  decision every 5 minutes (96 steps). Observation: demand, last output, current controls, the
  last interval's peak temperature and vibration (normalised to their limits), power, health
  and unmet demand.
- **Reward:** −(energy / rated input + 0.3 · stress + 10 · unmet demand + 2 · warning minutes / 5).
- **Safety shield**, applied to every controller (agent and baselines): clamp to the twin's
  ranges, at most 10 points of change per interval, and no increase once the last interval's
  temperature or vibration came within a quarter of the warning-to-alarm span of its warning
  limit. Interventions are counted and reported.
- **Baselines:** *nominal* (fixed utilisation target on the speed curve) and
  *demand-following* (2 % headroom over demand plus proportional feedback on the last
  shortfall, solved on the speed curve). Demand-following is a reasonable conventional
  controller, not a straw man.
- **Agent:** PPO (Stable-Baselines3, tanh 64×64 MLP, 150,000 steps, CPU). The trained actor
  is exported to `policy.npz` and run with numpy in the API, so the API needs no PyTorch.
- **Evaluation:** paired. Every controller sees the same 20 held-out demand profiles and
  noise (seeds 10000–10019); differences are reported with 95 % intervals (normal
  approximation).

## RL results (simulated, 20 held-out shifts per machine)

| Machine | Levers | Train s | Energy kWh (RL / DF / nominal) | Demand served % (RL / DF / nominal) | Stress (RL / DF / nominal) | Warning min (RL / DF / nominal) |
|---|---|---|---|---|---|---|
| CMP-302 | load, speed | 275.6 | 196.6 / 200.3 / 182.2 | 97.0 / 95.0 / 82.1 | 0.308 / 0.646 / 0.527 | 1.4 / 40.1 / 0.0 |
| MTR-202 | load, speed | 306.4 | 372.3 / 367.0 / 428.3 | 99.3 / 97.1 / 95.6 | 0.195 / 0.367 / 0.448 | 0.0 / 1.0 / 0.0 |
| PMP-101 | speed | 170.9 | 60.7 / 58.1 / 88.2 | 98.1 / 99.9 / 99.9 | 0.297 / 0.287 / 0.495 | 0.0 / 0.0 / 0.0 |
| GBX-501 | load | 133.9 | 115.1 / 102.0 / 126.1 | 99.7 / 96.9 / 99.1 | 0.768 / 0.717 / 0.815 | 0.0 / 0.0 / 0.0 |

| Machine | Energy kWh: RL − DF (95 % CI) | Demand served %: RL − DF (95 % CI) | Stress: RL − DF (95 % CI) | Warning min: RL − DF (95 % CI) |
|---|---|---|---|---|
| CMP-302 | −3.7 [−6.4, −1.0] | +2.0 [1.4, 2.6] | −0.338 [−0.353, −0.323] | −38.8 [−51.4, −26.1] |
| MTR-202 | +5.3 [2.3, 8.4] | +2.2 [1.9, 2.5] | −0.172 [−0.177, −0.166] | −1.0 [−3.0, 1.0] |
| PMP-101 | +2.5 [1.2, 3.8] | −1.8 [−2.1, −1.6] | +0.010 [0.001, 0.019] | +0.0 [0.0, 0.0] |
| GBX-501 | +13.1 [12.7, 13.5] | +2.8 [2.6, 3.0] | +0.051 [0.050, 0.052] | +0.0 [0.0, 0.0] |

Per shift, mean over 20 held-out shifts; DF = demand-following. 150,000 PPO steps per machine,
one training seed; training times are wall-clock in Docker on a laptop CPU with the dev stack running.

What the numbers say:
- **CMP-302 (load and speed):** RL used less energy than demand-following (−3.7 kWh per shift),
  met more demand (+2.0 points) and spent 38.8 fewer minutes beyond a warning limit. Nominal
  used less energy still, but met only 82 % of demand.
- **MTR-202 (load and speed):** RL met more demand (+2.2 points) with lower stress, but used
  more energy than demand-following (+5.3 kWh).
- **PMP-101 (VFD speed only):** RL is worse than demand-following on energy (+2.5 kWh) and on
  demand served (−1.8 points). A plausible reason, not tested: for an affinity-law pump,
  following demand on the speed curve is already close to optimal.
- **GBX-501 (load only):** RL met more demand (+2.8 points) but used 13 % more energy and ran
  with slightly higher stress.

So the agent is not better than a well-designed conventional controller in general: it wins
clearly on one machine, trades energy for served demand on two, and loses on one.

## M6 limitations

- The twin is the data generator. A policy or operating point that looks good here has been
  tested only against the model that produced the training data.
- The health-stress index is a relative ranking, not a calibrated life model.
- The RL task assumes the demand is observed each interval and the controls act exactly.
  Real drives have dead time, ramp limits and process constraints that are not modelled.
- 20 evaluation shifts per machine. Differences whose 95 % interval includes 0 are not
  distinguishable from noise.
- One training seed per machine; results across seeds were not measured.

## Running it

```bash
# from ml/, with the rl extra (CPU PyTorch)
pip install -e '.[rl]' --extra-index-url https://download.pytorch.org/whl/cpu
industrialtwin-rl --fleet ../services/simulator/fleet.json --out ../models/rl --machines CMP-302
# or in Docker (writes to the shared models volume the API reads)
docker compose --profile ml run --rm rl-trainer
```

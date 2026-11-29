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

"""Constants shared by training and inference. Changing any of them changes the features,
so the bundle records them and inference refuses a bundle built with different values."""

from industrialtwin_common.messages import FAILURE_HEALTH

METRICS: tuple[str, ...] = (
    "temperature_c",
    "vibration_mm_s",
    "pressure_bar",
    "current_a",
    "power_kw",
    "rpm",
    "utilization_pct",
)
MACHINE_TYPES: tuple[str, ...] = ("pump", "motor", "compressor", "fan", "gearbox")

RESAMPLE = "1min"
FFILL_LIMIT_MIN = 5  # bridge short sensor gaps; longer gaps stay missing
WINDOWS_MIN: tuple[int, ...] = (15, 60)
# Long trend window: slow degradation is invisible in an hour of noisy data.
TREND_WINDOW_MIN = 360
MIN_HISTORY_MIN = 30  # rows with less history than this are not used / not predicted
LIFE_GAP_MIN = 45  # a reporting gap this long starts a new machine life (maintenance)

FORECAST_HORIZONS_MIN: tuple[int, ...] = (15, 30, 60)
RISK_HORIZON_H = 24  # failure-risk task: "fails within the next 24 h"
RUL_CAP_H = 72  # remaining-useful-life labels are capped (piecewise-linear RUL)
TRAIN_STRIDE_MIN = 5  # use one row every N minutes for training (rows are autocorrelated)

__all__ = [
    "FAILURE_HEALTH",
    "FFILL_LIMIT_MIN",
    "FORECAST_HORIZONS_MIN",
    "LIFE_GAP_MIN",
    "MACHINE_TYPES",
    "METRICS",
    "MIN_HISTORY_MIN",
    "RESAMPLE",
    "RISK_HORIZON_H",
    "RUL_CAP_H",
    "TRAIN_STRIDE_MIN",
    "TREND_WINDOW_MIN",
    "WINDOWS_MIN",
]

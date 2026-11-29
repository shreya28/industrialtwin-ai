"""Candidate models and baselines for each task (pipelines include imputation)."""

import platform
import sys
from collections.abc import Callable
from typing import Any

import numpy as np
from sklearn.dummy import DummyClassifier, DummyRegressor
from sklearn.ensemble import (
    HistGradientBoostingClassifier,
    HistGradientBoostingRegressor,
    RandomForestClassifier,
    RandomForestRegressor,
)
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import StandardScaler

ALGORITHMS = ("random_forest", "xgboost", "gradient_boosting")


def _imputer() -> SimpleImputer:
    # Median learned on training data only; indicators let trees use "value was missing".
    return SimpleImputer(strategy="median", add_indicator=True, keep_empty_features=True)


def load_xgboost() -> Any:
    """Import XGBoost with a clear message when its OpenMP runtime is missing (macOS)."""
    try:
        import xgboost
    except Exception as exc:  # XGBoostError subclasses differ by version
        hint = ""
        if sys.platform == "darwin":
            hint = (
                " On macOS, XGBoost needs libomp: install it (brew install libomp) or set "
                "DYLD_FALLBACK_LIBRARY_PATH to scikit-learn's bundled .dylibs folder "
                "(see ml/README.md)."
            )
        raise RuntimeError(f"XGBoost could not be loaded: {exc}.{hint}") from exc
    return xgboost


def regressor(name: str, seed: int) -> Pipeline:
    if name == "random_forest":
        model: Any = RandomForestRegressor(
            n_estimators=150, min_samples_leaf=3, max_features=0.5, n_jobs=-1, random_state=seed
        )
    elif name == "gradient_boosting":
        model = HistGradientBoostingRegressor(max_iter=300, learning_rate=0.06, random_state=seed)
    elif name == "xgboost":
        model = load_xgboost().XGBRegressor(
            n_estimators=400,
            max_depth=6,
            learning_rate=0.05,
            subsample=0.8,
            colsample_bytree=0.7,
            tree_method="hist",
            n_jobs=-1,
            random_state=seed,
        )
    elif name == "baseline_mean":
        model = DummyRegressor(strategy="mean")
    elif name == "baseline_ridge":
        return make_pipeline(_imputer(), StandardScaler(), Ridge(alpha=1.0))
    else:
        raise ValueError(f"unknown regressor {name}")
    return make_pipeline(_imputer(), model)


def classifier(name: str, seed: int, positive_rate: float) -> Pipeline:
    if name == "random_forest":
        model: Any = RandomForestClassifier(
            n_estimators=200,
            min_samples_leaf=3,
            max_features=0.5,
            class_weight="balanced_subsample",
            n_jobs=-1,
            random_state=seed,
        )
    elif name == "gradient_boosting":
        model = HistGradientBoostingClassifier(
            max_iter=300, learning_rate=0.06, class_weight="balanced", random_state=seed
        )
    elif name == "xgboost":
        weight = (1 - positive_rate) / max(positive_rate, 1e-6)
        model = load_xgboost().XGBClassifier(
            n_estimators=400,
            max_depth=6,
            learning_rate=0.05,
            subsample=0.8,
            colsample_bytree=0.7,
            tree_method="hist",
            scale_pos_weight=weight,
            eval_metric="logloss",
            n_jobs=-1,
            random_state=seed,
        )
    elif name == "baseline_prior":
        model = DummyClassifier(strategy="prior")
    elif name == "baseline_logistic":
        return make_pipeline(
            _imputer(),
            StandardScaler(),
            LogisticRegression(class_weight="balanced", max_iter=2_000),
        )
    else:
        raise ValueError(f"unknown classifier {name}")
    return make_pipeline(_imputer(), model)


Factory = Callable[[str, int], Pipeline]


def library_versions() -> dict[str, str]:
    import joblib
    import numpy
    import pandas
    import sklearn

    versions = {
        "python": platform.python_version(),
        "numpy": numpy.__version__,
        "pandas": pandas.__version__,
        "scikit-learn": sklearn.__version__,
        "joblib": joblib.__version__,
    }
    try:
        versions["xgboost"] = load_xgboost().__version__
    except RuntimeError:
        versions["xgboost"] = "unavailable"
    return versions


def positive_proba(model: Any, X: Any) -> np.ndarray:
    """P(class 1). A model fitted on a single class (tiny data, a CV fold) has one column."""
    proba = model.predict_proba(X)
    classes = list(getattr(model, "classes_", [0, 1]))
    if 1 not in classes:
        return np.zeros(len(proba))
    return np.asarray(proba[:, classes.index(1)], dtype=float)

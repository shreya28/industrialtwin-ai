"""Predictive-maintenance models for IndustrialTwin AI.

Pipeline: PostgreSQL readings -> 1-minute frames per machine life -> limit-normalised,
backward-looking features -> per-task models (Random Forest, XGBoost, gradient boosting)
compared against simple baselines -> a versioned bundle the API loads for inference.
"""

__version__ = "0.1.0"

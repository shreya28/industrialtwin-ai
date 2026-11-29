# ML workspace — not yet implemented

**Status: planned (milestones 3–4).** No models or training code exist yet.

Planned layout:

```
ml/
  pyproject.toml        # torch, scikit-learn, xgboost, shap, pandas (kept separate from the API)
  industrialtwin_ml/
    features/           # windowing, spectral (FFT) and statistical features
    anomaly/            # Isolation Forest baseline, LSTM autoencoder (PyTorch)
    rul/                # remaining-useful-life regression (XGBoost) + SHAP explanations
    registry.py         # versioned model artefacts + metrics
  notebooks/            # exploration only; production code lives in the package
  data/                 # git-ignored
  artifacts/            # git-ignored
```

The ML stack lives in its own environment so the API image stays small; the API will load
exported artefacts (ONNX / joblib) for inference.

#!/usr/bin/env bash
# Lint, type-check and test the ML package (ml/). Used by `npm run check:ml`.
set -euo pipefail
cd "$(dirname "$0")/../ml"
PY=.venv/bin/python
if [[ "$(uname)" == "Darwin" ]]; then
  # XGBoost needs the OpenMP runtime; without Homebrew libomp, use scikit-learn's bundled copy.
  DYLD_FALLBACK_LIBRARY_PATH="$($PY -c 'import os, sklearn; print(os.path.join(os.path.dirname(sklearn.__file__), ".dylibs"))')"
  export DYLD_FALLBACK_LIBRARY_PATH
fi
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/mypy industrialtwin_ml tests
.venv/bin/pytest -q

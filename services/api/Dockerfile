# syntax=docker/dockerfile:1
# Build context: repository root (the API depends on libs/python/industrialtwin-common and
# the ML package in ml/). The same image runs the model trainer (docker compose --profile ml).
#   docker build -f services/api/Dockerfile .
FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# XGBoost needs the OpenMP runtime.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY libs/python/industrialtwin-common /libs/industrialtwin-common
RUN pip install /libs/industrialtwin-common

COPY ml/pyproject.toml ml/README.md /libs/industrialtwin-ml/
COPY ml/industrialtwin_ml /libs/industrialtwin-ml/industrialtwin_ml
# ML_EXTRAS=rl adds Stable-Baselines3 + CPU PyTorch for training the RL agents (the
# rl-trainer service). The API itself runs trained policies with numpy and does not need it.
ARG ML_EXTRAS=""
RUN pip install --extra-index-url https://download.pytorch.org/whl/cpu \
    "/libs/industrialtwin-ml${ML_EXTRAS:+[$ML_EXTRAS]}"

COPY services/api/pyproject.toml services/api/README.md ./
COPY services/api/app ./app
RUN pip install .

COPY services/api/alembic.ini ./
COPY services/api/migrations ./migrations

RUN useradd --create-home --uid 10001 appuser \
    && mkdir /models && chown appuser /models
USER appuser

# Trained model bundles (a volume in docker compose; see ml/README.md).
ENV MODEL_DIR=/models

EXPOSE 8000
# Readiness, not just liveness: the database must answer and be at the migration head.
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=6 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/readyz', timeout=4)"
# One worker per container: live WebSocket fan-out and the background jobs are in-process
# (see docs/DEPLOYMENT.md, Known limitations). The app writes its own access log with
# request IDs, so uvicorn's is off. Behind a reverse proxy set FORWARDED_ALLOW_IPS so client
# addresses come from X-Forwarded-For. On SIGTERM uvicorn stops accepting connections and
# gives in-flight requests 20 s; the lifespan then flushes queued readings.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--no-access-log", "--timeout-graceful-shutdown", "20"]

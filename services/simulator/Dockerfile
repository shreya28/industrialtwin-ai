# syntax=docker/dockerfile:1
# Build context: repository root.
#   docker build -f services/simulator/Dockerfile .
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY libs/python/industrialtwin-common /libs/industrialtwin-common
RUN pip install /libs/industrialtwin-common

COPY services/simulator/pyproject.toml ./
COPY services/simulator/industrialtwin_sim ./industrialtwin_sim
COPY services/simulator/fleet.json ./fleet.json
RUN pip install .

RUN useradd --create-home --uid 10001 appuser
USER appuser

ENV SIM_FLEET_FILE=/app/fleet.json
CMD ["python", "-m", "industrialtwin_sim"]

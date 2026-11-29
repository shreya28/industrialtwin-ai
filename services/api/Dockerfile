# syntax=docker/dockerfile:1
# Build context: repository root (the API depends on libs/python/industrialtwin-common).
#   docker build -f services/api/Dockerfile .
FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY libs/python/industrialtwin-common /libs/industrialtwin-common
RUN pip install /libs/industrialtwin-common

COPY services/api/pyproject.toml services/api/README.md ./
COPY services/api/app ./app
RUN pip install .

COPY services/api/alembic.ini ./
COPY services/api/migrations ./migrations

RUN useradd --create-home --uid 10001 appuser
USER appuser

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

"""FastAPI application factory."""

import hmac
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app import __version__
from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging, request_id_var
from app.core.observability import REGISTRY, RUNTIME_COLLECTOR, RequestContextMiddleware
from app.core.readiness import readiness
from app.db.session import dispose_engine, get_sessionmaker
from app.integrations.api_keys import record_request
from app.telemetry.runtime import TelemetryRuntime

logger = logging.getLogger("app.public_api")
startup_logger = logging.getLogger("app.startup")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    runtime: TelemetryRuntime = app.state.telemetry
    await runtime.start()
    try:
        yield
    finally:
        await runtime.stop()
        await dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, settings.effective_log_format)
    errors, warnings = settings.production_problems()
    for warning in warnings:
        startup_logger.warning("Configuration: %s", warning)
    if errors:
        for error in errors:
            startup_logger.error("Configuration: %s", error)
        raise RuntimeError(f"Refusing to start ({settings.environment}): " + "; ".join(errors))

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if settings.environment != "production" else None,
    )
    # Created here (not in the lifespan) so handlers can always reach it; the lifespan only
    # starts and stops its background tasks.
    app.state.telemetry = TelemetryRuntime(settings)
    RUNTIME_COLLECTOR.runtime = app.state.telemetry
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-API-Key",
            "X-Request-ID",
            "X-Correlation-ID",
        ],
        expose_headers=["X-Request-ID", "X-Correlation-ID", "Content-Disposition"],
        max_age=600,
    )

    public_prefix = f"{settings.api_v1_prefix}/public"

    @app.middleware("http")
    async def record_public_api_requests(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Milestone 11: every request made with an API key is recorded (the audit trail
        and the rate-limit counter). The key itself is never logged."""
        if not request.url.path.startswith(public_prefix):
            return await call_next(request)
        started = time.monotonic()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            duration_ms = int((time.monotonic() - started) * 1000)
            key_id = getattr(request.state, "api_key_id", None)
            client_ip = request.client.host if request.client else None
            logger.info(
                "public api %s %s -> %d (%d ms)",
                request.method,
                request.url.path,
                status_code,
                duration_ms,
                extra={"api_key_id": str(key_id) if key_id else None},
            )
            if key_id is not None:
                try:
                    async with get_sessionmaker()() as session:
                        await record_request(
                            session,
                            row_id=getattr(request.state, "api_request_row", None),
                            api_key_id=key_id,
                            method=request.method,
                            path=request.url.path,
                            status_code=status_code,
                            duration_ms=duration_ms,
                            client_ip=client_ip,
                        )
                except Exception:
                    logger.exception("Could not record a public API request")

    # Outermost of the app's middleware (added last): request IDs, security headers, body
    # size limit, metrics and the access log cover everything below it.
    app.add_middleware(
        RequestContextMiddleware,
        max_body_bytes=settings.max_request_bytes,
        hsts=settings.environment in ("staging", "production"),
    )

    @app.exception_handler(Exception)
    async def unhandled_error(request: Request, exc: Exception) -> JSONResponse:
        """Never send a stack trace to a client; the request ID links the reply to the log."""
        request_id = request_id_var.get() or "-"
        return JSONResponse(
            {"detail": "Internal server error", "request_id": request_id},
            status_code=500,
            headers={"X-Request-ID": request_id},
        )

    @app.get("/healthz", include_in_schema=False)
    async def liveness() -> dict[str, str]:
        """Process liveness only — use /readyz for readiness, /api/v1/health for details."""
        return {"status": "alive"}

    @app.get("/readyz", include_in_schema=False)
    async def ready(request: Request) -> JSONResponse:
        ok, report = await readiness(
            request.app.state.telemetry, settings.dependency_timeout_seconds
        )
        return JSONResponse(report, status_code=200 if ok else 503)

    @app.get("/metrics", include_in_schema=False)
    async def metrics(request: Request) -> Response:
        """Prometheus metrics. Needs METRICS_TOKEN as a bearer token when one is set, and
        is off in staging/production without one."""
        token = settings.metrics_token
        if not settings.metrics_enabled or (
            token is None and settings.environment in ("staging", "production")
        ):
            return Response(status_code=404)
        if token is not None:
            sent = request.headers.get("authorization", "")
            expected = f"Bearer {token.get_secret_value()}"
            if not hmac.compare_digest(sent.encode(), expected.encode()):
                return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
        return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)

    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()

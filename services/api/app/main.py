"""FastAPI application factory."""

import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import dispose_engine, get_sessionmaker
from app.integrations.api_keys import record_request
from app.telemetry.runtime import TelemetryRuntime

logger = logging.getLogger("app.public_api")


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
    configure_logging(settings.log_level)

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if settings.environment != "production" else None,
    )
    # Created here (not in the lifespan) so handlers can always reach it; the lifespan only
    # starts and stops its background tasks.
    app.state.telemetry = TelemetryRuntime(settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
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
                            api_key_id=key_id,
                            method=request.method,
                            path=request.url.path,
                            status_code=status_code,
                            duration_ms=duration_ms,
                            client_ip=client_ip,
                        )
                except Exception:
                    logger.exception("Could not record a public API request")

    @app.get("/healthz", include_in_schema=False)
    async def liveness() -> dict[str, str]:
        """Process liveness only — use /api/v1/health for dependency status."""
        return {"status": "alive"}

    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()

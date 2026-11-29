"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import dispose_engine
from app.telemetry.runtime import TelemetryRuntime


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

    @app.get("/healthz", include_in_schema=False)
    async def liveness() -> dict[str, str]:
        """Process liveness only — use /api/v1/health for dependency status."""
        return {"status": "alive"}

    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()

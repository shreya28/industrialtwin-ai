"""Readiness: can this API process serve traffic right now?

Liveness (``/healthz``) only says the process runs. Readiness (``/readyz``) also requires:
the database answers, the schema is at the migration head this code expects (an API started
against an un-migrated database would fail on the first query), and the background workers
have been started. It returns 503 otherwise, so orchestrators and the reverse proxy keep
traffic away until it is ready. Worker states are reported for diagnosis but do not make the
process unready: one stuck job should not take the whole API out of rotation; alert on
``itw_worker_last_success_age_seconds`` instead.
"""

import asyncio
import logging
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import text

from app.core.workers import workers
from app.db.session import get_engine

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


@lru_cache(maxsize=1)
def expected_heads() -> frozenset[str] | None:
    """Migration head(s) shipped with this code, or None when the scripts are not present."""
    if not MIGRATIONS_DIR.is_dir():
        return None
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        config = Config()
        config.set_main_option("script_location", str(MIGRATIONS_DIR))
        return frozenset(ScriptDirectory.from_config(config).get_heads())
    except Exception:
        logger.exception("Could not read migration heads")
        return None


async def _database(timeout_s: float) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        async with asyncio.timeout(timeout_s), get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
            rows = (await conn.execute(text("SELECT version_num FROM alembic_version"))).all()
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__}
    current = frozenset(r[0] for r in rows)
    expected = expected_heads()
    result: dict[str, Any] = {
        "ok": True,
        "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        "migration": sorted(current),
    }
    if expected is not None and current != expected:
        result["ok"] = False
        result["error"] = f"schema at {sorted(current)}, code expects {sorted(expected)}"
    return result


async def readiness(runtime: Any, timeout_s: float) -> tuple[bool, dict[str, Any]]:
    db = await _database(timeout_s)
    started = bool(getattr(runtime, "started", False))
    now = time.time()
    worker_report = {
        w.name: {
            "state": w.state,
            "restarts": w.restarts,
            "stale": w.stale(now),
            **({"last_error": w.last_error} if w.last_error else {}),
        }
        for w in workers()
    }
    ready = db["ok"] and started
    return ready, {
        "status": "ready" if ready else "not_ready",
        "checks": {"database": db, "workers_started": started},
        "workers": worker_report,
    }

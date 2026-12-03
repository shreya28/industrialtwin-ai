"""Supervision and health of the API's background workers.

Each worker loop (ingest writer, alert engine, predictions, webhooks, ...) runs under
:func:`supervise`: if it ever stops — an exception that escaped the loop's own handling, or
an unexpected return — it is logged, counted and restarted with exponential backoff instead of
silently disappearing. Loops call :func:`beat` after each successful cycle, so readiness and
metrics can tell a running-but-stuck worker from a healthy one.
"""

import asyncio
import logging
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from typing import Any, Literal

logger = logging.getLogger(__name__)

WorkerState = Literal["starting", "running", "restarting", "stopped"]


@dataclass
class WorkerStatus:
    name: str
    state: WorkerState = "starting"
    started_at: float = field(default_factory=time.time)
    restarts: int = 0
    last_error: str | None = None
    last_beat: float | None = None
    # Expected time between beats; None for event-driven workers that do not beat.
    interval_s: float | None = None

    def beat_age_s(self, now: float | None = None) -> float | None:
        if self.last_beat is None:
            return None
        return (now or time.time()) - self.last_beat

    def stale(self, now: float | None = None) -> bool:
        """No successful cycle for more than 3 intervals (plus a minute of slack)."""
        if self.interval_s is None:
            return False
        now = now or time.time()
        reference = self.last_beat if self.last_beat is not None else self.started_at
        return now - reference > 3 * self.interval_s + 60


_registry: dict[str, WorkerStatus] = {}


def workers() -> list[WorkerStatus]:
    return sorted(_registry.values(), key=lambda w: w.name)


def beat(name: str) -> None:
    """Record a successful cycle of a worker (cheap; safe to call when unsupervised)."""
    status = _registry.get(name)
    if status is not None:
        status.last_beat = time.time()


def reset() -> None:
    """Forget all workers (tests and app restarts)."""
    _registry.clear()


async def supervise(
    name: str,
    factory: Callable[[], Coroutine[Any, Any, None]],
    *,
    interval_s: float | None = None,
    min_backoff_s: float = 1.0,
    max_backoff_s: float = 60.0,
) -> None:
    status = WorkerStatus(name=name, interval_s=interval_s)
    _registry[name] = status
    backoff = min_backoff_s
    try:
        while True:
            status.state = "running"
            started = time.monotonic()
            try:
                await factory()
                status.last_error = "returned unexpectedly"
                logger.error("Worker %s stopped unexpectedly; restarting", name)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                status.last_error = type(exc).__name__
                logger.exception("Worker %s crashed; restarting in %.0fs", name, backoff)
            status.state = "restarting"
            status.restarts += 1
            # A worker that ran fine for a while before failing starts again quickly.
            if time.monotonic() - started > 5 * max_backoff_s:
                backoff = min_backoff_s
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, max_backoff_s)
    finally:
        status.state = "stopped"

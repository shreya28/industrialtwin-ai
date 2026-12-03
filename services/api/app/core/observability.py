"""Request context, security headers, request-size limits and Prometheus metrics.

:class:`RequestContextMiddleware` is a pure ASGI middleware, outermost among the app's own
middleware. For every HTTP request it:

* assigns a request ID (a safe incoming ``X-Request-ID`` is kept, otherwise a new one) and a
  correlation ID (``X-Correlation-ID``, defaulting to the request ID), makes both available to
  every log line, and returns both as response headers;
* rejects bodies larger than ``MAX_REQUEST_BYTES`` with 413 before the app reads them;
* adds security headers (``nosniff``, ``DENY`` framing, a locked-down CSP for JSON, and HSTS
  when HTTPS is in use);
* records request count and latency by route template (never by raw path, which would
  explode metric cardinality and could leak identifiers) and writes one access-log line.

WebSocket connections get a request ID too, so their log lines can be correlated.
"""

import logging
import re
import time
import uuid
from collections.abc import Iterable
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily
from prometheus_client.registry import Collector
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import correlation_id_var, request_id_var
from app.core.workers import workers

logger = logging.getLogger("app.access")

REGISTRY = CollectorRegistry(auto_describe=True)

HTTP_REQUESTS = Counter(
    "itw_http_requests_total",
    "HTTP requests by method, route template and status code.",
    ["method", "route", "status"],
    registry=REGISTRY,
)
HTTP_LATENCY = Histogram(
    "itw_http_request_duration_seconds",
    "HTTP request latency by method and route template.",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
    registry=REGISTRY,
)
HTTP_IN_PROGRESS = Gauge(
    "itw_http_requests_in_progress", "HTTP requests being handled.", registry=REGISTRY
)
WEBSOCKET_SESSIONS = Counter(
    "itw_websocket_sessions_total", "WebSocket connections opened.", registry=REGISTRY
)
ML_INFERENCE = Histogram(
    "itw_ml_inference_seconds",
    "Time to run the predictive-maintenance models for one machine.",
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
    registry=REGISTRY,
)
LLM_REQUESTS = Counter(
    "itw_llm_requests_total",
    "Language-model calls made by the copilot, by model and outcome.",
    ["model", "outcome"],
    registry=REGISTRY,
)
LLM_TOKENS = Counter(
    "itw_llm_tokens_total",
    "Language-model tokens used by the copilot, by model and kind.",
    ["model", "kind"],
    registry=REGISTRY,
)
LLM_LATENCY = Histogram(
    "itw_llm_request_duration_seconds",
    "Latency of copilot language-model calls.",
    ["model"],
    buckets=(0.25, 0.5, 1, 2.5, 5, 10, 20, 40, 60, 120),
    registry=REGISTRY,
)

_SAFE_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")

# JSON API responses never need scripts, frames or plugins. /docs (non-production only) loads
# Swagger UI from a CDN, so it is left without a CSP.
_API_CSP = b"default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
_BASE_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
)
_DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", []):
        if key == name:
            return bytes(value).decode("latin-1")
    return None


def _safe_id(value: str | None) -> str | None:
    return value if value and _SAFE_ID.match(value) else None


def _route_template(scope: Scope) -> str:
    route = scope.get("route")
    path = getattr(route, "path", None)
    return str(path) if path else "unmatched"


class RequestTooLargeError(Exception):
    pass


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, *, max_body_bytes: int, hsts: bool) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes
        self.hsts = hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        request_id = _safe_id(_header(scope, b"x-request-id")) or uuid.uuid4().hex
        correlation_id = _safe_id(_header(scope, b"x-correlation-id")) or request_id
        request_id_var.set(request_id)
        correlation_id_var.set(correlation_id)
        scope.setdefault("state", {})["request_id"] = request_id
        if scope["type"] == "websocket":
            WEBSOCKET_SESSIONS.inc()
            await self.app(scope, receive, send)
            return
        await self._http(scope, receive, send, request_id, correlation_id)

    async def _http(
        self, scope: Scope, receive: Receive, send: Send, request_id: str, correlation_id: str
    ) -> None:
        method: str = scope["method"]
        path: str = scope["path"]
        started = time.perf_counter()
        status = 500
        is_https = scope.get("scheme") == "https"

        declared = _header(scope, b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > self.max_body_bytes:
            await self._reject_too_large(send, request_id)
            self._observe(method, "unmatched", 413, started, path)
            return

        received = 0
        too_large = False
        replaced = False

        async def limited_receive() -> Message:
            nonlocal received, too_large
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body_bytes:
                    too_large = True
                    raise RequestTooLargeError
            return message

        async def send_with_headers(message: Message) -> None:
            nonlocal status, replaced
            if too_large:
                # The app turned the aborted read into its own error reply (FastAPI answers
                # 400 for a body it could not read); answer 413 instead.
                if not replaced:
                    replaced = True
                    status = 413
                    await self._reject_too_large(send, request_id)
                return
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = list(message.get("headers", []))
                present = {k.lower() for k, _ in headers}
                headers.append((b"x-request-id", request_id.encode()))
                headers.append((b"x-correlation-id", correlation_id.encode()))
                for key, value in _BASE_SECURITY_HEADERS:
                    if key not in present:
                        headers.append((key, value))
                if b"content-security-policy" not in present and not path.startswith(_DOCS_PATHS):
                    headers.append((b"content-security-policy", _API_CSP))
                if self.hsts and is_https:
                    headers.append(
                        (b"strict-transport-security", b"max-age=31536000; includeSubDomains")
                    )
                message["headers"] = headers
            await send(message)

        HTTP_IN_PROGRESS.inc()
        try:
            await self.app(scope, limited_receive, send_with_headers)
        except RequestTooLargeError:
            status = 413
            if not replaced:
                await self._reject_too_large(send, request_id)
        finally:
            HTTP_IN_PROGRESS.dec()
            client = scope.get("client")
            self._observe(
                method, _route_template(scope), status, started, path, client[0] if client else None
            )

    async def _reject_too_large(self, send: Send, request_id: str) -> None:
        body = b'{"detail":"Request body too large"}'
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"x-request-id", request_id.encode()),
                    *_BASE_SECURITY_HEADERS,
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    def _observe(
        self,
        method: str,
        route: str,
        status: int,
        started: float,
        path: str,
        client_ip: str | None = None,
    ) -> None:
        elapsed = time.perf_counter() - started
        HTTP_REQUESTS.labels(method, route, str(status)).inc()
        HTTP_LATENCY.labels(method, route).observe(elapsed)
        # Health probes and metric scrapes run every few seconds; keep them out of the log.
        if route in ("/healthz", "/readyz", "/metrics"):
            return
        level = logging.WARNING if status >= 500 else logging.INFO
        logger.log(
            level,
            "%s %s -> %d (%.1f ms)",
            method,
            route if route != "unmatched" else path[:200],
            status,
            elapsed * 1000,
            extra={
                "status": status,
                "duration_ms": round(elapsed * 1000, 1),
                "route": route,
                # After uvicorn's proxy-header handling: the real client behind the proxy.
                "client_ip": client_ip,
            },
        )


class RuntimeCollector(Collector):
    """Gauges read from the live runtime at scrape time (no background bookkeeping)."""

    def __init__(self) -> None:
        self.runtime: Any = None

    def collect(self) -> Iterable[Any]:
        rt = self.runtime
        now = time.time()
        up = GaugeMetricFamily(
            "itw_worker_up", "1 when a background worker is running.", labels=["worker"]
        )
        restarts = CounterMetricFamily(
            "itw_worker_restarts", "Times a background worker was restarted.", labels=["worker"]
        )
        age = GaugeMetricFamily(
            "itw_worker_last_success_age_seconds",
            "Seconds since a background worker last completed a cycle.",
            labels=["worker"],
        )
        for w in workers():
            up.add_metric([w.name], 1.0 if w.state == "running" else 0.0)
            restarts.add_metric([w.name], float(w.restarts))
            beat_age = w.beat_age_s(now)
            if beat_age is not None:
                age.add_metric([w.name], beat_age)
        yield up
        yield restarts
        yield age
        if rt is None:
            return
        yield GaugeMetricFamily(
            "itw_websocket_connections",
            "Open WebSocket subscribers.",
            value=rt.hub.subscriber_count,
        )
        yield CounterMetricFamily(
            "itw_hub_events_published",
            "Live events published to WebSocket clients.",
            value=rt.hub.published,
        )
        if rt.mqtt is not None:
            yield GaugeMetricFamily(
                "itw_mqtt_connected",
                "1 when the telemetry MQTT connection is up.",
                value=1.0 if rt.mqtt.connected else 0.0,
            )
        if rt.mqtt is not None:
            yield CounterMetricFamily(
                "itw_mqtt_connects",
                "Successful MQTT (re)connections.",
                value=float(getattr(rt.mqtt, "connect_count", 0)),
            )
        yield GaugeMetricFamily(
            "itw_ingest_queue_depth",
            "Readings waiting to be written.",
            value=rt.ingest.queue.qsize(),
        )
        for name, value in _ingest_counters(rt.ingest).items():
            yield GaugeMetricFamily(
                f"itw_ingest_{name}", f"Ingest counter since start: {name}.", value=value
            )
        yield GaugeMetricFamily(
            "itw_machines_registered", "Machines known to the API.", value=len(rt.registry)
        )


def _ingest_counters(ingest: Any) -> dict[str, float]:
    """The ingest service's integer counters (received, stored, duplicates, dropped...)."""
    return {
        f"{key}_total": float(value)
        for key, value in vars(ingest.stats).items()
        if isinstance(value, int) and not isinstance(value, bool)
    }


RUNTIME_COLLECTOR = RuntimeCollector()
REGISTRY.register(RUNTIME_COLLECTOR)

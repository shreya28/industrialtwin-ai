"""WebSocket stream: hello on connect, live events, clean unsubscribe on disconnect."""

import time
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from industrialtwin_common.messages import SimulatorStatus

from app.main import app
from app.telemetry.runtime import TelemetryRuntime


def _wait_for(condition: object, limit_s: float = 2.0) -> None:
    deadline = time.monotonic() + limit_s
    while not condition():  # type: ignore[operator]
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.01)


def test_stream_sends_hello_then_events_and_unsubscribes(fresh_runtime: TelemetryRuntime) -> None:
    fresh_runtime.simulator.status = SimulatorStatus(
        online=True, factory_id="TEST-PLANT", running=True, updated_at=datetime.now(UTC)
    )
    client = TestClient(app)  # no `with`: the lifespan (MQTT, DB loaders) is not needed
    with client.websocket_connect("/api/v1/ws/live") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        assert hello["simulator"]["running"] is True

        _wait_for(lambda: fresh_runtime.hub.subscriber_count == 1)
        event = {"type": "state", "machine_id": "PMP-1", "state": "offline"}
        ws.portal.call(fresh_runtime.hub.publish, event)
        assert ws.receive_json() == event

    # Disconnecting removes the subscription, so publishing no longer queues anything.
    _wait_for(lambda: fresh_runtime.hub.subscriber_count == 0)


def test_hello_without_simulator(fresh_runtime: TelemetryRuntime) -> None:
    with TestClient(app).websocket_connect("/api/v1/ws/live") as ws:
        assert ws.receive_json() == {"type": "hello", "simulator": None}

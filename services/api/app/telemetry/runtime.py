"""Wires MQTT, ingestion, the offline watchdog and the simulator gateway together, and ties
their background tasks to the FastAPI lifespan."""

import asyncio
import contextlib
import logging
from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import Depends, Request
from industrialtwin_common.mqtt import MqttService, MqttSettings
from industrialtwin_common.topics import (
    ROOT,
    SIMULATOR_SEGMENT,
    SIMULATOR_STATUS_SUBSCRIPTION,
    TELEMETRY_SUBSCRIPTION,
)

from app.analytics.recommendations import RecommendationJob
from app.analytics.rollup import RollupJob
from app.core.config import Settings
from app.core.workers import reset as reset_workers
from app.core.workers import supervise
from app.integrations.manager import IntegrationManager
from app.integrations.webhooks import WebhookJob
from app.ml.service import PredictionService
from app.ml.twin import TwinService
from app.operations.engine import AlertEngine
from app.operations.notify import NotificationService, build_channels
from app.telemetry.hub import Hub
from app.telemetry.ingest import IngestService
from app.telemetry.registry import MachineRegistry
from app.telemetry.simulator import SimulatorGateway

logger = logging.getLogger(__name__)


class TelemetryRuntime:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.hub = Hub()
        self.registry = MachineRegistry()
        self.ingest = IngestService(
            self.registry,
            self.hub,
            batch_size=settings.ingest_batch_size,
            flush_interval_s=settings.ingest_flush_interval_s,
            queue_size=settings.ingest_queue_size,
            stale_after_s=settings.machine_stale_after_s,
        )
        self.simulator = SimulatorGateway(self.hub, timeout_s=settings.simulator_command_timeout_s)
        self.mqtt: MqttService | None = None
        if settings.mqtt_enabled:
            self.mqtt = MqttService(
                MqttSettings(
                    host=settings.mqtt_host,
                    port=settings.mqtt_port,
                    client_id=settings.mqtt_client_id,
                    username=settings.mqtt_username,
                    password=settings.mqtt_password,
                    # Readings published while the API is restarting are queued by the
                    # broker and delivered on reconnect; ingest de-duplicates redeliveries.
                    clean_session=not settings.mqtt_persistent_session,
                ),
                subscriptions=[(TELEMETRY_SUBSCRIPTION, 1), (SIMULATOR_STATUS_SUBSCRIPTION, 1)],
                on_message=self._route,
            )
            self.simulator.mqtt = self.mqtt
        self.predictions = PredictionService(
            self.registry,
            self.hub,
            model_dir=settings.model_dir,
            window_min=settings.prediction_window_min,
            drift_interval_s=settings.drift_interval_s,
        )
        #: Milestone 6: the digital twin (simulation only; no machine control).
        self.twin = TwinService(settings.fleet_file, self.predictions)
        #: Milestone 7: notifications and the alert engine.
        self.notifier = NotificationService(
            build_channels(settings.notification_channel_list, self.hub)
        )
        self.alerts = AlertEngine(
            self.hub,
            self.notifier,
            clear_hold_s=settings.alert_clear_hold_s,
            # Predictions older than three cycles are stale (the model stopped or the
            # machine went quiet); risk and health alerts then clear.
            prediction_max_age_s=max(3 * settings.prediction_interval_s, 300.0),
            maintenance_notice_h=settings.maintenance_notice_h,
        )
        self.rollups = RollupJob(settings.analytics_interval_s)
        self.recommendations = RecommendationJob(settings.recommendation_interval_s)
        #: Milestone 11: external connectors, weather sources and webhook delivery.
        self.integrations: IntegrationManager | None = None
        self.webhooks: WebhookJob | None = None
        if settings.integrations_enabled:
            self.integrations = IntegrationManager(
                self.ingest, self.registry, interval_s=settings.integration_status_interval_s
            )
            self.webhooks = WebhookJob(
                settings.webhook_interval_s,
                request_retention_days=settings.api_request_retention_days,
            )
        self._tasks: list[asyncio.Task[None]] = []
        #: True once the background workers have been started (readiness).
        self.started = False

    async def _route(self, topic: str, payload: bytes) -> None:
        parts = topic.split("/")
        if len(parts) == 4 and parts[0] == ROOT and parts[2] == SIMULATOR_SEGMENT:
            await self.simulator.handle_status(topic, payload)
        else:
            await self.ingest.handle_message(topic, payload)

    async def start(self) -> None:
        reset_workers()
        try:
            await self.registry.refresh()
            await self.ingest.load_states()
            await self.predictions.intelligence.close_stale_episodes()
        except Exception:
            # The database may still be starting; the registry reloads on first use.
            logger.exception("Could not load machines/states at startup; continuing")
        st = self.settings
        self._spawn("ingest-writer", self.ingest.run_writer)
        self._spawn("offline-watchdog", self.ingest.run_watchdog, interval_s=1.0)
        if self.mqtt is not None:
            self._spawn("mqtt", self.mqtt.run)
        else:
            logger.info("MQTT ingestion disabled (MQTT_ENABLED=false)")
        if st.predictions_enabled:
            self._spawn(
                "predictions",
                lambda: self.predictions.run_forever(st.prediction_interval_s),
                interval_s=st.prediction_interval_s,
            )
        if st.alerts_enabled:
            self._spawn(
                "alerts",
                lambda: self.alerts.run_forever(st.alert_interval_s),
                interval_s=st.alert_interval_s,
            )
        if st.analytics_enabled:
            self._spawn(
                "analytics-rollups", self.rollups.run_forever, interval_s=st.analytics_interval_s
            )
            self._spawn(
                "analytics-recommendations",
                self.recommendations.run_forever,
                interval_s=st.recommendation_interval_s,
            )
        if self.integrations is not None:
            self._spawn(
                "integrations",
                self.integrations.run_forever,
                interval_s=st.integration_status_interval_s,
            )
        if self.webhooks is not None:
            self._spawn("webhooks", self.webhooks.run_forever, interval_s=st.webhook_interval_s)
        self.started = True

    def _spawn(
        self,
        name: str,
        factory: Callable[[], Coroutine[Any, Any, None]],
        *,
        interval_s: float | None = None,
    ) -> None:
        """Run a background loop under supervision: restarted with backoff if it crashes."""
        self._tasks.append(
            asyncio.create_task(supervise(name, factory, interval_s=interval_s), name=name)
        )

    async def stop(self) -> None:
        if self.integrations is not None:
            await self.integrations.stop_all()
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tasks = []
        self.started = False
        try:
            await self.ingest.drain()
        except Exception:
            logger.exception("Could not write queued readings during shutdown")


def get_runtime(request: Request) -> TelemetryRuntime:
    runtime: TelemetryRuntime = request.app.state.telemetry
    return runtime


RuntimeDep = Annotated[TelemetryRuntime, Depends(get_runtime)]

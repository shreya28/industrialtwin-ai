"""Simulator process: ticks the engine and talks MQTT.

* Publishes one telemetry message per enabled machine every ``publish_interval_s``.
* Listens for commands on ``industrialtwin/{factory}/simulator/command``.
* Publishes a retained status on ``.../simulator/status`` periodically and after every
  command (with the command's result, which is how the API confirms delivery). A retained
  last-will marks the simulator offline if it dies.
"""

import asyncio
import contextlib
import logging
import time

from industrialtwin_common.messages import SimulatorCommand
from industrialtwin_common.mqtt import LastWill, MqttService, MqttSettings, MqttUnavailableError
from industrialtwin_common.topics import (
    simulator_command_topic,
    simulator_status_topic,
    telemetry_topic,
)
from pydantic import TypeAdapter, ValidationError

from industrialtwin_sim.config import SimSettings
from industrialtwin_sim.engine import Simulator
from industrialtwin_sim.fleet import load_fleet

logger = logging.getLogger("industrialtwin_sim")
_command_adapter: TypeAdapter[SimulatorCommand] = TypeAdapter(SimulatorCommand)


class SimulatorApp:
    def __init__(self, settings: SimSettings) -> None:
        self.settings = settings
        fleet = load_fleet(settings.fleet_file)
        self.sim = Simulator(
            fleet,
            publish_interval_s=settings.publish_interval_s,
            time_scale=settings.time_scale,
            seed=settings.seed,
        )
        self.sim.running = settings.autostart
        factory = fleet.factory_id
        self.status_topic = simulator_status_topic(factory)
        self.mqtt = MqttService(
            MqttSettings(
                host=settings.mqtt_host,
                port=settings.mqtt_port,
                client_id=settings.client_id,
                username=settings.mqtt_username,
                password=settings.mqtt_password,
            ),
            subscriptions=[(simulator_command_topic(factory), 1)],
            on_message=self._on_command,
            on_connect=self.publish_status,
            last_will=LastWill(
                topic=self.status_topic, payload=self.sim.status(online=False).to_json()
            ),
        )
        self._wake = asyncio.Event()
        self._last_publish_error = 0.0

    async def publish_status(self) -> None:
        with contextlib.suppress(MqttUnavailableError):
            await self.mqtt.publish(self.status_topic, self.sim.status().to_json(), retain=True)

    async def _on_command(self, topic: str, payload: bytes) -> None:
        try:
            command = _command_adapter.validate_json(payload)
        except ValidationError as exc:
            logger.warning("Rejected invalid command on %s: %s", topic, exc.errors()[:3])
            return
        result = self.sim.apply(command)
        if result.ok:
            logger.info("Applied command %s (%s)", command.action, command.command_id)
        else:
            logger.warning("Command %s failed: %s", command.action, result.error)
        await self.publish_status()
        self._wake.set()  # pick up a new interval or start immediately

    async def _publish_telemetry(self) -> None:
        for message in self.sim.tick():
            topic = telemetry_topic(message.factory_id, message.machine_id)
            try:
                await self.mqtt.publish(topic, message.to_json(), qos=1)
                self.sim.messages_published += 1
            except MqttUnavailableError as exc:
                # Readings are not buffered while the broker is down; log at most every 10 s.
                now = time.monotonic()
                if now - self._last_publish_error > 10:
                    logger.warning("Dropping telemetry, broker unavailable: %s", exc)
                    self._last_publish_error = now
                return

    async def run(self) -> None:
        mqtt_task = asyncio.create_task(self.mqtt.run(), name="mqtt")
        last_status = 0.0
        try:
            await self.mqtt.wait_connected(10)
            logger.info(
                "Simulating %d machines for %s (interval %.1fs, time scale %.0fx, %s)",
                len(self.sim.machines),
                self.sim.factory_id,
                self.sim.publish_interval_s,
                self.sim.time_scale,
                "running" if self.sim.running else "stopped",
            )
            while True:
                started = time.monotonic()
                if self.mqtt.connected:
                    await self._publish_telemetry()
                    if started - last_status >= self.settings.status_interval_s:
                        await self.publish_status()
                        last_status = started
                # Sleep the remainder of the interval; a command can cut it short.
                remaining = self.sim.publish_interval_s - (time.monotonic() - started)
                self._wake.clear()
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(max(0.0, remaining)):
                        await self._wake.wait()
        finally:
            # Best-effort clean "offline" status (the last-will covers crashes).
            with contextlib.suppress(MqttUnavailableError):
                await self.mqtt.publish(
                    self.status_topic, self.sim.status(online=False).to_json(), retain=True
                )
            mqtt_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await mqtt_task


def main() -> None:
    settings = SimSettings()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    logging.getLogger("aiomqtt").setLevel(logging.WARNING)
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(SimulatorApp(settings).run())


if __name__ == "__main__":
    main()

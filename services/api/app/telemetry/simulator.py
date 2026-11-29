"""Control channel to the simulator process, over MQTT.

The API publishes a command and waits for the simulator's next status message whose
``last_command`` echoes the command id. So a successful response means the simulator
actually applied the command, not merely that a message was sent.
"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime

from industrialtwin_common.messages import SimulatorCommand, SimulatorStatus
from industrialtwin_common.mqtt import MqttService, MqttUnavailableError
from industrialtwin_common.topics import (
    TopicError,
    parse_simulator_status_topic,
    simulator_command_topic,
)
from pydantic import ValidationError

from app.telemetry.hub import Hub

logger = logging.getLogger(__name__)


class SimulatorError(Exception):
    pass


class SimulatorUnavailableError(SimulatorError):
    """No broker connection, or no simulator online."""


class SimulatorTimeoutError(SimulatorError):
    """The simulator did not acknowledge in time."""


class SimulatorRejectedError(SimulatorError):
    """The simulator received the command but refused it."""


class SimulatorGateway:
    def __init__(self, hub: Hub, *, timeout_s: float = 3.0) -> None:
        self.hub = hub
        self.timeout_s = timeout_s
        self.mqtt: MqttService | None = None
        self.status: SimulatorStatus | None = None
        self.status_received_at: datetime | None = None
        self._waiters: dict[uuid.UUID, asyncio.Future[SimulatorStatus]] = {}

    async def handle_status(self, topic: str, payload: bytes) -> None:
        try:
            factory_id = parse_simulator_status_topic(topic)
            status = SimulatorStatus.model_validate_json(payload)
        except (TopicError, ValidationError) as exc:
            logger.warning("Ignoring invalid simulator status on %s: %s", topic, exc)
            return
        if status.factory_id != factory_id:
            logger.warning("Ignoring simulator status: topic/payload factory differ")
            return
        changed_online = self.status is None or self.status.online != status.online
        self.status = status
        self.status_received_at = datetime.now(UTC)
        if changed_online:
            logger.info("Simulator %s is %s", factory_id, "online" if status.online else "offline")
        if status.last_command is not None:
            waiter = self._waiters.pop(status.last_command.command_id, None)
            if waiter is not None and not waiter.done():
                waiter.set_result(status)
        self.hub.publish({"type": "simulator", "status": status.model_dump(mode="json")})

    async def send(self, command: SimulatorCommand) -> SimulatorStatus:
        if self.mqtt is None or not self.mqtt.connected:
            raise SimulatorUnavailableError("API is not connected to the MQTT broker")
        if self.status is None or not self.status.online:
            raise SimulatorUnavailableError("simulator is not running or has not reported yet")

        loop = asyncio.get_running_loop()
        waiter: asyncio.Future[SimulatorStatus] = loop.create_future()
        self._waiters[command.command_id] = waiter
        try:
            await self.mqtt.publish(
                simulator_command_topic(self.status.factory_id),
                command.model_dump_json(by_alias=True).encode(),
                qos=1,
            )
            async with asyncio.timeout(self.timeout_s):
                status = await waiter
        except MqttUnavailableError as exc:
            raise SimulatorUnavailableError(str(exc)) from exc
        except TimeoutError:
            raise SimulatorTimeoutError(
                f"simulator did not acknowledge within {self.timeout_s:g}s"
            ) from None
        finally:
            self._waiters.pop(command.command_id, None)

        result = status.last_command
        if result is not None and not result.ok:
            raise SimulatorRejectedError(result.error or "command rejected")
        return status

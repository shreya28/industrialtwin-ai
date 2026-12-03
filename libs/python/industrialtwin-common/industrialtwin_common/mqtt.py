"""Reusable asyncio MQTT service with automatic reconnection.

Wraps aiomqtt (paho-mqtt under the hood) so the event loop is never blocked. One
``MqttService`` owns one broker connection:

* ``run()`` connects, (re)subscribes, dispatches incoming messages to ``on_message`` and
  reconnects with exponential backoff + jitter whenever the connection drops. Cancel the
  task to shut down.
* ``publish()`` sends on the live connection, or raises ``MqttUnavailableError`` so callers
  can decide whether to drop, retry or report — it never silently queues.

Handlers run inline in the receive loop: keep them fast and hand heavy work to a queue.
"""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

import aiomqtt

logger = logging.getLogger(__name__)

MessageHandler = Callable[[str, bytes], Awaitable[None]]


@dataclass(frozen=True)
class MqttSettings:
    host: str
    port: int = 1883
    client_id: str | None = None
    username: str | None = None
    password: str | None = None
    keepalive_s: int = 30
    # False = persistent session: the broker remembers our subscriptions and queues QoS 1
    # messages while we are disconnected (needs a fixed client_id). Use it for consumers
    # that must not lose data across restarts.
    clean_session: bool = True
    min_backoff_s: float = 1.0
    max_backoff_s: float = 30.0
    # Verify the broker's certificate against the system CAs (or ``tls_ca_file``) and
    # encrypt the connection.
    tls: bool = False
    tls_ca_file: str | None = None


@dataclass(frozen=True)
class LastWill:
    """Message the broker publishes on our behalf if we disconnect uncleanly."""

    topic: str
    payload: bytes
    qos: int = 1
    retain: bool = True


class MqttUnavailableError(RuntimeError):
    """Raised by ``publish`` when there is no live broker connection."""


def _as_bytes(payload: object) -> bytes:
    if isinstance(payload, bytes):
        return payload
    if isinstance(payload, bytearray):
        return bytes(payload)
    if payload is None:
        return b""
    return str(payload).encode()


class MqttService:
    def __init__(
        self,
        settings: MqttSettings,
        *,
        subscriptions: Sequence[tuple[str, int]] = (),
        on_message: MessageHandler | None = None,
        on_connect: Callable[[], Awaitable[None]] | None = None,
        last_will: LastWill | None = None,
    ) -> None:
        self._settings = settings
        self._subscriptions = list(subscriptions)
        self._on_message = on_message
        self._on_connect = on_connect
        self._last_will = last_will
        self._client: aiomqtt.Client | None = None
        self._connected = asyncio.Event()
        self.connect_count = 0
        #: Why the last connection attempt failed or dropped (cleared on connect).
        self.last_error: str | None = None

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    async def wait_connected(self, limit_s: float) -> bool:
        try:
            async with asyncio.timeout(limit_s):
                await self._connected.wait()
        except TimeoutError:
            return False
        return True

    def _make_client(self) -> aiomqtt.Client:
        s = self._settings
        will = None
        if self._last_will:
            w = self._last_will
            will = aiomqtt.Will(topic=w.topic, payload=w.payload, qos=w.qos, retain=w.retain)
        return aiomqtt.Client(
            hostname=s.host,
            port=s.port,
            identifier=s.client_id,
            username=s.username,
            password=s.password,
            keepalive=s.keepalive_s,
            will=will,
            clean_session=s.clean_session,
            tls_params=aiomqtt.TLSParameters(ca_certs=s.tls_ca_file) if s.tls else None,
        )

    async def run(self) -> None:
        """Connect and process messages forever, reconnecting on failure."""
        s = self._settings
        backoff = s.min_backoff_s
        while True:
            try:
                async with self._make_client() as client:
                    self._client = client
                    for topic, qos in self._subscriptions:
                        await client.subscribe(topic, qos=qos)
                    self.connect_count += 1
                    self.last_error = None
                    self._connected.set()
                    backoff = s.min_backoff_s
                    logger.info(
                        "MQTT connected to %s:%d as %s (subscriptions: %s)",
                        s.host,
                        s.port,
                        s.client_id or "<random>",
                        ", ".join(t for t, _ in self._subscriptions) or "none",
                    )
                    if self._on_connect:
                        await self._on_connect()
                    async for message in client.messages:
                        await self._dispatch(str(message.topic), _as_bytes(message.payload))
                # aiomqtt only leaves the loop above by raising; treat a clean exit as a drop.
                logger.warning("MQTT message stream ended; reconnecting")
            except aiomqtt.MqttError as exc:
                self.last_error = str(exc) or type(exc).__name__
                logger.warning(
                    "MQTT connection to %s:%d lost or refused (%s); retrying in %.1fs",
                    s.host,
                    s.port,
                    exc,
                    backoff,
                )
            finally:
                self._client = None
                self._connected.clear()
            # Jitter spreads reconnects when many clients lose the broker at once.
            await asyncio.sleep(backoff * random.uniform(0.8, 1.2))  # noqa: S311 - not crypto
            backoff = min(backoff * 2, s.max_backoff_s)

    async def _dispatch(self, topic: str, payload: bytes) -> None:
        if self._on_message is None:
            return
        try:
            await self._on_message(topic, payload)
        except Exception:
            # One bad message must never take down the connection.
            logger.exception("MQTT handler failed for topic %s", topic)

    async def publish(
        self, topic: str, payload: bytes, *, qos: int = 1, retain: bool = False
    ) -> None:
        client = self._client
        if client is None:
            raise MqttUnavailableError("not connected to the MQTT broker")
        try:
            await client.publish(topic, payload, qos=qos, retain=retain)
        except aiomqtt.MqttError as exc:
            raise MqttUnavailableError(str(exc)) from exc

"""Outdoor conditions per site from a weather provider.

* ``open_meteo``: Open-Meteo's forecast API ``current`` block. No key needed.
* ``openweathermap``: OpenWeatherMap's current-weather API. Needs a key, read from the
  integration's ``secret_env`` variable; without it no request is made.

Readings are stored exactly as returned (unit conversions only where the provider is asked
for metric units), one row per site, provider and observation time. Missing fields stay
empty; nothing is estimated or simulated. A failed fetch stores nothing and marks the
integration as failing.
"""

import asyncio
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.integrations.config import MappingError, WeatherConfig, parse_number
from app.integrations.connectors import Connector, ConnectorContext, ProbeResult
from app.integrations.secrets import SecretUnavailableError, read_secret
from app.models import EnvironmentReading


class WeatherError(RuntimeError):
    """The provider could not be reached or returned something unusable."""


@dataclass(frozen=True)
class Observation:
    observed_at: datetime
    temperature_c: float | None
    relative_humidity_pct: float | None
    pressure_hpa: float | None
    wind_speed_ms: float | None
    precipitation_mm: float | None


def _num(data: Any, key: str) -> float | None:
    if not isinstance(data, dict):
        return None
    try:
        return parse_number(data.get(key), key)
    except MappingError as exc:
        raise WeatherError(f"provider returned an invalid value: {exc}") from None


def parse_open_meteo(data: Any) -> Observation:
    current = data.get("current") if isinstance(data, dict) else None
    if not isinstance(current, dict) or not isinstance(current.get("time"), int | float):
        raise WeatherError("provider response has no current observation")
    return Observation(
        observed_at=datetime.fromtimestamp(current["time"], UTC),
        temperature_c=_num(current, "temperature_2m"),
        relative_humidity_pct=_num(current, "relative_humidity_2m"),
        pressure_hpa=_num(current, "surface_pressure"),
        wind_speed_ms=_num(current, "wind_speed_10m"),
        precipitation_mm=_num(current, "precipitation"),
    )


def parse_openweathermap(data: Any) -> Observation:
    if not isinstance(data, dict) or not isinstance(data.get("dt"), int | float):
        raise WeatherError("provider response has no observation time")
    main, wind, rain = data.get("main"), data.get("wind"), data.get("rain")
    return Observation(
        observed_at=datetime.fromtimestamp(data["dt"], UTC),
        temperature_c=_num(main, "temp"),
        relative_humidity_pct=_num(main, "humidity"),
        pressure_hpa=_num(main, "pressure"),
        wind_speed_ms=_num(wind, "speed"),
        precipitation_mm=_num(rain, "1h"),  # absent when it has not rained
    )


async def fetch_observation(
    client: httpx.AsyncClient, cfg: WeatherConfig, api_key: str | None
) -> Observation:
    settings = get_settings()
    if cfg.provider == "open_meteo":
        url = settings.open_meteo_url
        params: dict[str, Any] = {
            "latitude": cfg.latitude,
            "longitude": cfg.longitude,
            "current": (
                "temperature_2m,relative_humidity_2m,surface_pressure,wind_speed_10m,precipitation"
            ),
            "wind_speed_unit": "ms",
            "timeformat": "unixtime",
            "timezone": "UTC",
        }
        parse = parse_open_meteo
    else:
        if not api_key:
            raise SecretUnavailableError(
                "OpenWeatherMap needs an API key in the secret_env variable"
            )
        url = settings.openweathermap_url
        params = {"lat": cfg.latitude, "lon": cfg.longitude, "units": "metric", "appid": api_key}
        parse = parse_openweathermap
    try:
        response = await client.get(url, params=params)
    except httpx.HTTPError as exc:
        # Never include the request URL: it can carry the key.
        raise WeatherError(f"provider unreachable ({type(exc).__name__})") from None
    if response.status_code in (401, 403):
        raise WeatherError("provider rejected the request (check the API key)")
    if response.status_code == 429:
        raise WeatherError("provider rate limit reached")
    if response.status_code >= 400:
        raise WeatherError(f"provider answered HTTP {response.status_code}")
    try:
        data = response.json()
    except ValueError:
        raise WeatherError("provider response is not JSON") from None
    return parse(data)


class WeatherSource(Connector):
    min_backoff_s = 60.0
    max_backoff_s = 1_800.0

    def __init__(self, ctx: ConnectorContext) -> None:
        super().__init__(ctx)
        self.cfg: WeatherConfig = ctx.config

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=get_settings().weather_timeout_s,
            transport=self.ctx.http_transport,
            follow_redirects=False,
            headers={"User-Agent": "IndustrialTwinAI-weather/1"},
        )

    def _key(self) -> str | None:
        key = read_secret(self.ctx.secret_env, self.ctx.organization_slug)
        if self.cfg.provider == "openweathermap" and not key:
            raise SecretUnavailableError(
                f"{self.ctx.secret_env or 'secret_env'} must hold the OpenWeatherMap API key"
            )
        return key

    async def sync_once(self, client: httpx.AsyncClient) -> bool:
        """Fetch and store one observation; True when it was new."""
        observation = await fetch_observation(client, self.cfg, self._key())
        self.count("fetches")
        stmt = (
            pg_insert(EnvironmentReading)
            .values(
                site_id=self.ctx.site_id,
                integration_id=self.ctx.integration_id,
                provider=self.cfg.provider,
                fetched_at=datetime.now(UTC),
                latitude=self.cfg.latitude,
                longitude=self.cfg.longitude,
                **asdict(observation),
            )
            .on_conflict_do_nothing(constraint="uq_environment_site_provider_time")
            .returning(EnvironmentReading.id)
        )
        async with get_sessionmaker()() as session:
            stored = (await session.execute(stmt)).first() is not None
            await session.commit()
        self.count("stored" if stored else "duplicates")
        self.note_success()
        self.set_connected(True, f"Fetching from {self.cfg.provider}")
        return stored

    async def session(self) -> None:
        async with self._client() as client:
            while True:
                await self.sync_once(client)
                await asyncio.sleep(self.cfg.interval_s)

    async def test(self) -> ProbeResult:
        try:
            async with self._client() as client:
                observation = await fetch_observation(client, self.cfg, self._key())
        except (WeatherError, SecretUnavailableError) as exc:
            return ProbeResult(False, str(exc))
        detail = {
            k: v.isoformat() if isinstance(v, datetime) else v
            for k, v in asdict(observation).items()
        }
        return ProbeResult(True, f"{self.cfg.provider} returned an observation", detail)

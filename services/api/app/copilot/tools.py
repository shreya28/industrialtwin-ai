"""The copilot's tools: the only way it can read data.

Each tool has a strict argument model (unknown fields, bad ids, out-of-range numbers and
unknown enum values are rejected before anything runs) and an executor that calls an
existing API endpoint through ``InternalApi``. That client sends the request in-process to
this same application with the caller's own session token, so the endpoint's
organization, site and role checks run exactly as for a browser request. A tool can only
reach what the user could reach in the UI, and there is no tool for arbitrary queries.

Every result is compact (a model reads it) and records the source records it came from,
the sites whose data it holds, and when that data was produced. Free text from records
(titles, notes, descriptions) is truncated and is passed to the model as data inside a tool
result, never as instructions.
"""

import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.api.access import Access
from app.auth.permissions import Permission
from app.copilot.llm import ToolSpec

logger = logging.getLogger(__name__)

API = "/api/v1"
MAX_TEXT = 300  # characters kept from any free-text field
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
TAG_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,47}$"
INCIDENT_REF = re.compile(r"^(?:INC-)?(\d{1,9})$", re.IGNORECASE)


class ToolError(Exception):
    """A tool could not run; the message is safe to show to the model and the user."""


class ApiError(ToolError):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code


def text(value: Any, limit: int = MAX_TEXT) -> str | None:
    """Free text from a record, made safe to quote: control characters removed, truncated."""
    if value is None:
        return None
    s = _CONTROL.sub(" ", str(value)).strip()
    return s if len(s) <= limit else s[: limit - 1] + "…"


def rnd(value: Any, digits: int = 2) -> float | None:
    return None if value is None else round(float(value), digits)


class InternalApi:
    """Calls this application's own API as the signed-in user (in-process, no network)."""

    def __init__(self, app: Any, token: str) -> None:
        self._client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://copilot.internal",
            headers={"Authorization": f"Bearer {token}"},
            timeout=30.0,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _send(self, method: str, path: str, **kwargs: Any) -> Any:
        if not path.startswith(API + "/"):
            raise ToolError("internal path not allowed")  # defensive: tools build fixed paths
        resp = await self._client.request(method, path, **kwargs)
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail")
            except ValueError:
                detail = None
            if resp.status_code == 404:
                raise ApiError(404, text(detail) or "Not found among the records you can access")
            if resp.status_code == 403:
                raise ApiError(403, f"Not permitted for your role: {text(detail) or ''}".strip())
            if resp.status_code == 422:
                raise ApiError(422, f"Invalid request: {text(str(detail), 400)}")
            raise ApiError(resp.status_code, text(str(detail)) or f"HTTP {resp.status_code}")
        return resp.json()

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        clean = {k: v for k, v in (params or {}).items() if v is not None}
        return await self._send("GET", path, params=clean)

    async def post(self, path: str, body: dict[str, Any]) -> Any:
        return await self._send("POST", path, json=body)


@dataclass
class Source:
    type: str  # machine | alert | incident | work_order | prediction | anomaly | ...
    id: str
    label: str
    link: str | None = None
    at: str | None = None  # when the underlying data was produced

    def key(self) -> tuple[str, str]:
        return (self.type, self.id)

    def as_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "id": self.id,
            "label": self.label,
            "link": self.link,
            "at": self.at,
        }


@dataclass
class ToolOutput:
    data: dict[str, Any]
    sources: list[Source] = field(default_factory=list)
    site_ids: set[str] = field(default_factory=set)
    chart: dict[str, Any] | None = None
    action: dict[str, Any] | None = None


@dataclass
class MachineRef:
    id: str
    tag: str
    name: str
    machine_type: str
    site_code: str
    site_id: str | None


class ToolContext:
    def __init__(self, api: InternalApi, access: Access, now: datetime | None = None) -> None:
        self.api = api
        self.access = access
        self.now = now or datetime.now(UTC)
        self._machines: list[MachineRef] | None = None
        self._site_by_code = {s.code: str(s.id) for s in access.sites.values()}

    async def machines(self) -> list[MachineRef]:
        """Every machine the caller can see (through GET /machines, which enforces access)."""
        if self._machines is None:
            found: list[MachineRef] = []
            offset = 0
            while True:
                page = await self.api.get(f"{API}/machines", {"limit": 100, "offset": offset})
                for m in page["items"]:
                    found.append(
                        MachineRef(
                            id=m["id"],
                            tag=m["machine_id"],
                            name=m["name"],
                            machine_type=m["machine_type"],
                            site_code=m["factory_id"],
                            site_id=self._site_by_code.get(m["factory_id"]),
                        )
                    )
                offset += len(page["items"])
                if not page["items"] or offset >= page["total"]:
                    break
            self._machines = found
        return self._machines

    async def machine(self, ref: str) -> MachineRef:
        ref = ref.strip()
        machines = await self.machines()
        for m in machines:
            if ref == m.id or ref.lower() == m.tag.lower():
                return m
        for m in machines:
            if ref.lower() == m.name.lower():
                return m
        raise ToolError(f"No machine {text(ref, 60)!r} among the machines you can access")

    async def machine_by_id(self, machine_id: str) -> MachineRef | None:
        for m in await self.machines():
            if m.id == machine_id:
                return m
        return None

    def site(self, ref: str) -> str:
        """A site id from an id, code or name, among the caller's sites only."""
        ref = ref.strip()
        for s in self.access.sites.values():
            if ref in (str(s.id), s.code) or ref.lower() in (s.code.lower(), s.name.lower()):
                return str(s.id)
        raise ToolError(f"No site {text(ref, 60)!r} among the sites you can access")

    def site_code_for(self, site_id: str) -> str:
        for s in self.access.sites.values():
            if str(s.id) == site_id:
                return s.code
        return site_id


# --- argument models ---------------------------------------------------------------------


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


Ref = Field(min_length=1, max_length=64)


class MachineType(StrEnum):
    PUMP = "pump"
    MOTOR = "motor"
    COMPRESSOR = "compressor"
    FAN = "fan"
    GEARBOX = "gearbox"


class MachineStateArg(StrEnum):
    NORMAL = "normal"
    DEGRADED = "degraded"
    WARNING = "warning"
    CRITICAL = "critical"
    OFFLINE = "offline"


class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    HIGH = "high"
    CRITICAL = "critical"


class Metric(StrEnum):
    TEMPERATURE = "temperature_c"
    VIBRATION = "vibration_mm_s"
    PRESSURE = "pressure_bar"
    CURRENT = "current_a"
    POWER = "power_kw"
    RPM = "rpm"
    UTILIZATION = "utilization_pct"


class Granularity(StrEnum):
    AUTO = "auto"
    HOUR = "hour"
    DAY = "day"
    WEEK = "week"
    MONTH = "month"


class ListMachinesArgs(Args):
    site: str | None = Field(default=None, max_length=64, description="Site code, name or id")
    machine_type: MachineType | None = None
    state: MachineStateArg | None = None


class MachineArgs(Args):
    machine: str = Field(
        min_length=1, max_length=64, description="Machine tag (e.g. PMP-101), name or id"
    )


class SensorTrendArgs(MachineArgs):
    hours: int = Field(default=24, ge=1, le=168, description="How far back to look")
    metrics: list[Metric] | None = Field(default=None, max_length=7)


class RiskArgs(Args):
    machine: str | None = Field(default=None, max_length=64)
    site: str | None = Field(default=None, max_length=64)
    limit: int = Field(default=10, ge=1, le=50)


class HealthChangeArgs(MachineArgs):
    hours: int = Field(default=24, ge=1, le=720)


class AnomalyArgs(Args):
    machine: str | None = Field(default=None, max_length=64)
    site: str | None = Field(default=None, max_length=64)
    hours: int = Field(default=24, ge=1, le=720)
    severity: Literal["warning", "critical"] | None = None
    limit: int = Field(default=20, ge=1, le=50)


class AlertArgs(Args):
    machine: str | None = Field(default=None, max_length=64)
    site: str | None = Field(default=None, max_length=64)
    active: bool = Field(default=True, description="Only alerts that are still active")
    severity: list[Severity] | None = Field(default=None, max_length=4)
    limit: int = Field(default=20, ge=1, le=50)


class IncidentListArgs(Args):
    machine: str | None = Field(default=None, max_length=64)
    site: str | None = Field(default=None, max_length=64)
    open: bool | None = Field(default=None, description="True: open only; False: closed only")
    severity: list[Severity] | None = Field(default=None, max_length=4)
    since_hours: int | None = Field(
        default=None, ge=1, le=24 * 90, description="Only incidents opened in the last N hours"
    )
    limit: int = Field(default=20, ge=1, le=50)


class IncidentArgs(Args):
    incident: str = Field(min_length=1, max_length=64, description="Incident id or INC-number")


class WorkOrderArgs(Args):
    machine: str | None = Field(default=None, max_length=64)
    site: str | None = Field(default=None, max_length=64)
    open: bool = True
    overdue: bool | None = None
    limit: int = Field(default=20, ge=1, le=50)


class MaintenanceArgs(Args):
    machine: str | None = Field(default=None, max_length=64)
    site: str | None = Field(default=None, max_length=64)


class RangeArgs(Args):
    site: list[str] | None = Field(default=None, max_length=20, description="Site codes/ids")
    machine: list[str] | None = Field(default=None, max_length=20, description="Machine tags")
    machine_type: MachineType | None = None
    days: int | None = Field(default=None, ge=1, le=366, description="Last N days (default 7)")
    start: datetime | None = None
    end: datetime | None = None
    granularity: Granularity = Granularity.AUTO

    @field_validator("start", "end")
    @classmethod
    def _aware(cls, v: datetime | None) -> datetime | None:
        return v if v is None or v.tzinfo else v.replace(tzinfo=UTC)


class FleetArgs(Args):
    site: str | None = Field(default=None, max_length=64)
    days: int = Field(default=1, ge=1, le=31)


class InsightArgs(RangeArgs):
    baseline_days: int = Field(default=14, ge=7, le=90)


class ChartMetric(StrEnum):
    ENERGY = "energy_kwh"
    AVG_POWER = "avg_power_kw"
    AVAILABILITY = "availability_pct"
    UTILIZATION = "utilization_pct"
    DOWNTIME = "downtime_hours"
    ABNORMAL = "abnormal_hours"
    DEGRADATION = "avg_degradation"
    FAILURES = "failures"


class ChartArgs(RangeArgs):
    metric: ChartMetric
    group_by: Literal["period", "site", "machine"] = "period"


class SimulationArgs(MachineArgs):
    demand_pct: float | None = Field(default=None, ge=10, le=110)


class OptimizationArgs(Args):
    site: str | None = Field(default=None, max_length=64)
    machine: list[str] | None = Field(default=None, max_length=12)
    energy: float = Field(default=1.0, ge=0, le=3)
    health: float = Field(default=1.0, ge=0, le=3)
    efficiency: float = Field(default=1.0, ge=0, le=3)
    risk: float = Field(default=1.0, ge=0, le=3)


class TimelineArgs(MachineArgs):
    limit: int = Field(default=15, ge=1, le=50)


class Priority(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class ProposeWorkOrderArgs(MachineArgs):
    title: str = Field(min_length=3, max_length=160)
    issue: str = Field(min_length=3, max_length=2_000)
    recommended_action: str = Field(min_length=3, max_length=2_000)
    priority: Priority = Priority.MEDIUM
    due_in_hours: int | None = Field(default=None, ge=1, le=24 * 90)
    recommendation_key: str | None = Field(default=None, max_length=120)
    incident: str | None = Field(default=None, max_length=64)


# --- helpers -------------------------------------------------------------------------------


def machine_link(machine_id: str, section: str | None = None) -> str:
    return f"/machines/{machine_id}" + (f"#{section}" if section else "")


def age_minutes(at: str | None, now: datetime) -> float | None:
    if not at:
        return None
    return round((now - datetime.fromisoformat(at)).total_seconds() / 60, 1)


def machine_source(m: MachineRef, at: str | None = None) -> Source:
    return Source("machine", m.id, f"{m.tag} · {m.name}", machine_link(m.id), at)


async def _range_params(ctx: ToolContext, a: RangeArgs) -> tuple[dict[str, Any], set[str]]:
    params: dict[str, Any] = {}
    if a.granularity is not Granularity.AUTO:  # the endpoint picks one from the range
        params["granularity"] = a.granularity.value
    if a.start or a.end:
        params["start"] = a.start.isoformat() if a.start else None
        params["end"] = a.end.isoformat() if a.end else None
    elif a.days:
        params["end"] = ctx.now.isoformat()
        params["start"] = (ctx.now - timedelta(days=a.days)).isoformat()
    site_ids = [ctx.site(s) for s in a.site or []]
    machine_ids = [(await ctx.machine(m)).id for m in a.machine or []]
    if site_ids:
        params["site_id"] = site_ids
    if machine_ids:
        params["machine_id"] = machine_ids
    if a.machine_type:
        params["machine_type"] = [a.machine_type.value]
    return params, set(site_ids)


def _analytics_link(scope: dict[str, Any], tab: str) -> str:
    return f"/analytics?tab={tab}&from={scope['start']}&to={scope['end']}"


def _scope(rep: dict[str, Any]) -> dict[str, Any]:
    s = rep["scope"]
    return {
        "start": s["start"],
        "end": s["end"],
        "granularity": s["granularity"],
        "timezone": s["timezone"],
        "sites": [x["code"] for x in s["sites"]],
        "machines": s["machines"],
        "data_through": s.get("data_through"),
        "notes": s.get("notes", []),
    }


# --- executors -----------------------------------------------------------------------------


async def list_machines(ctx: ToolContext, a: ListMachinesArgs) -> ToolOutput:
    params: dict[str, Any] = {"limit": 100}
    if a.site:
        params["site_id"] = ctx.site(a.site)
    if a.machine_type:
        params["machine_type"] = a.machine_type.value
    if a.state:
        params["state"] = a.state.value
    page = await ctx.api.get(f"{API}/machines", params)
    out = ToolOutput({"total": page["total"], "machines": []})
    for m in page["items"]:
        latest = m.get("latest") or {}
        out.data["machines"].append(
            {
                "tag": m["machine_id"],
                "name": text(m["name"], 80),
                "type": m["machine_type"],
                "site": m["factory_id"],
                "state": m["state"],
                "reasons": [text(r, 120) for r in m["reasons"][:3]],
                "last_reading_at": m["last_reading_at"],
                "latest": {
                    k: rnd(v) for k, v in (latest.get("metrics") or {}).items() if v is not None
                },
            }
        )
        out.sources.append(
            Source(
                "machine",
                m["id"],
                f"{m['machine_id']} · {m['name']}",
                machine_link(m["id"]),
                m["last_reading_at"],
            )
        )
        if sid := ctx._site_by_code.get(m["factory_id"]):
            out.site_ids.add(sid)
    return out


async def get_machine_status(ctx: ToolContext, a: MachineArgs) -> ToolOutput:
    m = await ctx.machine(a.machine)
    d = await ctx.api.get(f"{API}/machines/{m.id}")
    latest = d.get("latest") or {}
    metrics = {k: rnd(v) for k, v in (latest.get("metrics") or {}).items() if v is not None}
    data = {
        "tag": d["machine_id"],
        "name": text(d["name"], 80),
        "type": d["machine_type"],
        "site": d["factory_id"],
        "lifecycle_status": d["lifecycle_status"],
        "state": d["state"],
        "state_reasons": [text(r, 160) for r in d["reasons"][:5]],
        "state_since": d["state_since"],
        "last_reading_at": d["last_reading_at"],
        "data_age_minutes": age_minutes(d["last_reading_at"], ctx.now),
        "latest": metrics,
        "limits": {
            k: {kk: vv for kk, vv in v.items() if vv is not None}
            for k, v in (d.get("limits") or {}).items()
        },
        "rated_power_kw": d.get("rated_power_kw"),
        "rated_speed_rpm": d.get("rated_speed_rpm"),
        "simulated_health": rnd(latest.get("sim_health")),
    }
    return ToolOutput(
        data, [machine_source(m, d["last_reading_at"])], {m.site_id} if m.site_id else set()
    )


async def get_sensor_trend(ctx: ToolContext, a: SensorTrendArgs) -> ToolOutput:
    m = await ctx.machine(a.machine)
    end = ctx.now
    start = end - timedelta(hours=a.hours)
    bucket = max(60, int(a.hours * 3600 / 120))
    series = await ctx.api.get(
        f"{API}/machines/{m.id}/readings",
        {"start": start.isoformat(), "end": end.isoformat(), "bucket_s": bucket, "limit": 500},
    )
    detail = await ctx.api.get(f"{API}/machines/{m.id}")
    points = series["readings"]
    wanted = [x.value for x in a.metrics] if a.metrics else [x.value for x in Metric]
    stats: dict[str, Any] = {}
    for metric in wanted:
        values = [(p["time"], p[metric]) for p in points if p.get(metric) is not None]
        if not values:
            continue
        nums = [v for _, v in values]
        lim = (detail.get("limits") or {}).get(metric) or {}
        above_warn = (
            sum(1 for v in nums if lim.get("warn_high") is not None and v > lim["warn_high"])
            if lim
            else None
        )
        peak_at = max(values, key=lambda x: x[1])[0]
        stats[metric] = {
            "first": rnd(nums[0]),
            "last": rnd(nums[-1]),
            "min": rnd(min(nums)),
            "max": rnd(max(nums)),
            "mean": rnd(sum(nums) / len(nums)),
            "change": rnd(nums[-1] - nums[0]),
            "max_at": peak_at,
            "points": len(nums),
            "points_above_warn_high": above_warn,
            "limits": {k: v for k, v in lim.items() if v is not None},
        }
    data = {
        "tag": m.tag,
        "window": {"start": series["start"], "end": series["end"], "bucket_s": bucket},
        "readings_found": series["count"],
        "metrics": stats,
        "note": None if stats else "No readings in this window.",
    }
    last = points[-1]["time"] if points else None
    return ToolOutput(data, [machine_source(m, last)], {m.site_id} if m.site_id else set())


RISK_RANK = {"high": 2, "elevated": 1, "low": 0}
RISK_NOTE = (
    "failure_risk_level is the model's verdict: the raw failure_risk score compared with "
    "the model's calibrated alarm thresholds. The raw score is not a calibrated probability, "
    "so a score near 100% can still be level 'low'. Report the level first."
)


def _prediction(p: dict[str, Any]) -> dict[str, Any]:
    return {
        "created_at": p["created_at"],
        "window_end": p["window_end"],
        "model_version": p["model_version"],
        "degradation": rnd(p["degradation"], 3),
        "failure_risk": rnd(p["failure_risk"], 3),
        "failure_risk_level": p["failure_risk_level"],
        "rul_hours": rnd(p["rul_hours"], 1),
        "rul_capped": p["rul_capped"],
        "confidence": p["confidence"],
        "data_completeness": rnd(p["data_completeness"], 2),
    }


async def get_failure_risk(ctx: ToolContext, a: RiskArgs) -> ToolOutput:
    if a.machine:
        m = await ctx.machine(a.machine)
        health = await ctx.api.get(f"{API}/machines/{m.id}/health")
        risk = await ctx.api.get(f"{API}/machines/{m.id}/failure-risk")
        data = {
            "tag": m.tag,
            "health_score": rnd(health["health_score"], 1),
            "health_status": health["status"],
            "summary": text(health["summary"], 300),
            "failure_risk": rnd(risk["score"], 3),
            "risk_level": risk["level"],
            "horizon_hours": risk["horizon_hours"],
            "decision_threshold": risk["decision_threshold"],
            "how_to_read": RISK_NOTE,
            "rul_hours": rnd(risk["rul_hours"], 1),
            "prediction": _prediction(health["prediction"]),
            "stale": risk["stale"] or health["stale"],
        }
        src = Source(
            "prediction",
            health["prediction"]["id"],
            f"{m.tag} prediction",
            machine_link(m.id, "predictions"),
            health["prediction"]["created_at"],
        )
        return ToolOutput(data, [src], {m.site_id} if m.site_id else set())
    params = {"site_id": ctx.site(a.site) if a.site else None}
    preds = await ctx.api.get(f"{API}/predictions/latest", params)
    # The level is the model's decision (score against its calibrated alarm threshold);
    # the raw score is not calibrated, so rank by level first and only then by score.
    preds.sort(key=lambda p: (RISK_RANK.get(p["failure_risk_level"], 0), p["failure_risk"]))
    preds.reverse()
    out = ToolOutput(
        {
            "machines_with_prediction": len(preds),
            "how_to_read": RISK_NOTE,
            "ranking": [],
        }
    )
    for p in preds[: a.limit]:
        ref = await ctx.machine_by_id(p["machine_id"])
        out.data["ranking"].append({"tag": p["machine_tag"], **_prediction(p)})
        out.sources.append(
            Source(
                "prediction",
                p["id"],
                f"{p['machine_tag']} prediction",
                machine_link(p["machine_id"], "predictions"),
                p["created_at"],
            )
        )
        if ref and ref.site_id:
            out.site_ids.add(ref.site_id)
    if not preds:
        out.data["note"] = (
            "No predictions are stored for these machines (no trained model or no recent data)."
        )
    return out


async def get_health_change(ctx: ToolContext, a: HealthChangeArgs) -> ToolOutput:
    m = await ctx.machine(a.machine)
    start = ctx.now - timedelta(hours=a.hours)
    preds = await ctx.api.get(
        f"{API}/machines/{m.id}/predictions",
        {"start": start.isoformat(), "end": ctx.now.isoformat(), "limit": 1000},
    )
    preds.sort(key=lambda p: p["created_at"])
    data: dict[str, Any] = {"tag": m.tag, "hours": a.hours, "predictions": len(preds)}
    sources = [machine_source(m)]
    if not preds:
        data["note"] = f"No predictions were stored for {m.tag} in the last {a.hours} hours."
    else:
        first, last = preds[0], preds[-1]
        data |= {
            "first": _prediction(first),
            "last": _prediction(last),
            "degradation_change": rnd(last["degradation"] - first["degradation"], 3),
            "failure_risk_change": rnd(last["failure_risk"] - first["failure_risk"], 3),
            "max_failure_risk": rnd(max(p["failure_risk"] for p in preds), 3),
            "risk_levels_seen": sorted({p["failure_risk_level"] for p in preds}),
        }
        sources.append(
            Source(
                "prediction",
                last["id"],
                f"{m.tag} latest prediction",
                machine_link(m.id, "predictions"),
                last["created_at"],
            )
        )
    return ToolOutput(data, sources, {m.site_id} if m.site_id else set())


def _episode(e: dict[str, Any]) -> dict[str, Any]:
    return {
        "tag": e.get("machine_tag"),
        "started_at": e["started_at"],
        "last_seen_at": e["last_seen_at"],
        "ended_at": e["ended_at"],
        "severity": e["severity"],
        "status": e["status"],
        "category": text(e["category"], 60),
        "assessments": e["assessments"],
        "top_contributors": [
            {"sensor": c["sensor"], "share": rnd(c["share"], 2)} for c in e["contributions"][:3]
        ],
        "reasons": [text(r, 160) for r in e["reasons"][:3]],
        "model_version": e["model_version"],
    }


async def get_anomalies(ctx: ToolContext, a: AnomalyArgs) -> ToolOutput:
    out = ToolOutput({})
    if a.machine:
        m = await ctx.machine(a.machine)
        res = await ctx.api.get(f"{API}/machines/{m.id}/anomalies", {"hours": a.hours})
        episodes = res["episodes"]
        latest = res.get("latest")
        out.data["latest_assessment"] = (
            {
                "assessed_at": latest["assessed_at"],
                "severity": latest["severity"],
                "status": latest["status"],
                "category": text(latest["category"], 60),
                "top_contributors": [
                    {"sensor": c["sensor"], "share": rnd(c["share"], 2)}
                    for c in latest["contributions"][:3]
                ],
                "reasons": [text(r, 160) for r in latest["reasons"][:3]],
                "data_completeness": rnd(latest["data_completeness"], 2),
            }
            if latest
            else None
        )
        out.sources.append(machine_source(m, latest["assessed_at"] if latest else None))
        if m.site_id:
            out.site_ids.add(m.site_id)
    else:
        params: dict[str, Any] = {"hours": a.hours, "limit": 200}
        if a.site:
            params["site_id"] = ctx.site(a.site)
        if a.severity:
            params["severity"] = a.severity
        episodes = await ctx.api.get(f"{API}/anomalies", params)
    if a.severity:
        episodes = [e for e in episodes if e["severity"] == a.severity]
    out.data["hours"] = a.hours
    out.data["episodes_total"] = len(episodes)
    out.data["episodes"] = [_episode(e) for e in episodes[: a.limit]]
    for e in episodes[: a.limit]:
        out.sources.append(
            Source(
                "anomaly",
                e["id"],
                f"{e.get('machine_tag')} anomaly episode",
                machine_link(e["machine_id"], "anomalies"),
                e["started_at"],
            )
        )
        if ref := await ctx.machine_by_id(e["machine_id"]):
            if ref.site_id:
                out.site_ids.add(ref.site_id)
    return out


async def list_alerts(ctx: ToolContext, a: AlertArgs) -> ToolOutput:
    params: dict[str, Any] = {"limit": a.limit, "sort": "last_seen_at", "order": "desc"}
    if a.active:
        params["active"] = True
    if a.severity:
        params["severity"] = [s.value for s in a.severity]
    if a.machine:
        params["machine_id"] = (await ctx.machine(a.machine)).id
    if a.site:
        params["site_id"] = ctx.site(a.site)
    page = await ctx.api.get(f"{API}/alerts", params)
    out = ToolOutput({"total": page["total"], "alerts": []})
    for al in page["items"]:
        out.data["alerts"].append(
            {
                "tag": al["machine_tag"],
                "rule": al["rule"],
                "severity": al["severity"],
                "status": al["status"],
                "title": text(al["title"], 160),
                "description": text(al["description"]),
                "recommended_action": text(al["recommended_action"], 200),
                "first_seen_at": al["first_seen_at"],
                "last_seen_at": al["last_seen_at"],
                "occurrences": al["occurrences"],
                "simulated": al["simulated"],
                "incident": f"INC-{al['incident']['number']}" if al["incident"] else None,
            }
        )
        out.sources.append(
            Source(
                "alert",
                al["id"],
                f"{al['machine_tag']}: {text(al['title'], 80)}",
                machine_link(al["asset_id"], "operations"),
                al["last_seen_at"],
            )
        )
        if ref := await ctx.machine_by_id(al["asset_id"]):
            if ref.site_id:
                out.site_ids.add(ref.site_id)
    return out


async def list_incidents(ctx: ToolContext, a: IncidentListArgs) -> ToolOutput:
    params: dict[str, Any] = {"limit": 100, "sort": "opened_at", "order": "desc"}
    if a.open is not None:
        params["open"] = a.open
    if a.severity:
        params["severity"] = [s.value for s in a.severity]
    if a.machine:
        params["machine_id"] = (await ctx.machine(a.machine)).id
    if a.site:
        params["site_id"] = ctx.site(a.site)
    page = await ctx.api.get(f"{API}/incidents", params)
    items = page["items"]
    if a.since_hours:
        cutoff = ctx.now - timedelta(hours=a.since_hours)
        items = [i for i in items if datetime.fromisoformat(i["opened_at"]) >= cutoff]
    out = ToolOutput({"matching": len(items), "incidents": []})
    if a.since_hours and page["total"] > len(page["items"]):
        out.data["note"] = "Only the 100 most recent incidents were checked."
    for i in items[: a.limit]:
        out.data["incidents"].append(
            {
                "ref": f"INC-{i['number']}",
                "tag": i["machine_tag"],
                "title": text(i["title"], 160),
                "severity": i["severity"],
                "status": i["status"],
                "assignee": i["assignee"]["name"] if i["assignee"] else None,
                "opened_at": i["opened_at"],
                "resolved_at": i["resolved_at"],
                "alert_count": i["alert_count"],
            }
        )
        out.sources.append(
            Source(
                "incident",
                i["id"],
                f"INC-{i['number']} {text(i['title'], 80)}",
                f"/incidents/{i['id']}",
                i["opened_at"],
            )
        )
        if ref := await ctx.machine_by_id(i["asset_id"]):
            if ref.site_id:
                out.site_ids.add(ref.site_id)
    return out


async def _incident_id(ctx: ToolContext, ref: str) -> str:
    try:
        return str(uuid.UUID(ref))
    except ValueError:
        pass
    match = INCIDENT_REF.match(ref.strip())
    if not match:
        raise ToolError("Give an incident id or a reference like INC-12")
    number = int(match.group(1))
    page = await ctx.api.get(f"{API}/incidents", {"q": f"INC-{number}", "limit": 20})
    for i in page["items"]:
        if i["number"] == number:
            return str(i["id"])
    raise ToolError(f"No incident INC-{number} among the incidents you can access")


async def get_incident(ctx: ToolContext, a: IncidentArgs) -> ToolOutput:
    iid = await _incident_id(ctx, a.incident)
    d = await ctx.api.get(f"{API}/incidents/{iid}")
    data = {
        "ref": f"INC-{d['number']}",
        "tag": d["machine_tag"],
        "title": text(d["title"], 160),
        "description": text(d["description"], 600),
        "severity": d["severity"],
        "status": d["status"],
        "assignee": d["assignee"]["name"] if d["assignee"] else None,
        "opened_at": d["opened_at"],
        "acknowledged_at": d["acknowledged_at"],
        "resolved_at": d["resolved_at"],
        "root_cause": text(d["root_cause"]),
        "resolution": text(d["resolution"]),
        "alerts": [
            {
                "rule": al["rule"],
                "severity": al["severity"],
                "status": al["status"],
                "title": text(al["title"], 120),
                "last_seen_at": al["last_seen_at"],
            }
            for al in d["alerts"][:10]
        ],
        "work_orders": [
            {"ref": f"WO-{w['number']}", "title": text(w["title"], 120), "status": w["status"]}
            for w in d["work_orders"][:10]
        ],
        "recent_events": [
            {
                "at": e["at"],
                "kind": e["kind"],
                "note": text(e["note"], 200),
                "to_status": e["to_status"],
            }
            for e in d["events"][-8:]
        ],
    }
    sources = [
        Source(
            "incident",
            d["id"],
            f"INC-{d['number']} {text(d['title'], 80)}",
            f"/incidents/{d['id']}",
            d["opened_at"],
        )
    ]
    sources += [
        Source("work_order", w["id"], f"WO-{w['number']}", f"/maintenance/{w['id']}")
        for w in d["work_orders"][:10]
    ]
    m = await ctx.machine_by_id(d["asset_id"])
    return ToolOutput(data, sources, {m.site_id} if m and m.site_id else set())


async def list_work_orders(ctx: ToolContext, a: WorkOrderArgs) -> ToolOutput:
    params: dict[str, Any] = {"limit": a.limit, "open": a.open, "sort": "due_at", "order": "asc"}
    if a.overdue is not None:
        params["overdue"] = a.overdue
    if a.machine:
        params["machine_id"] = (await ctx.machine(a.machine)).id
    if a.site:
        params["site_id"] = ctx.site(a.site)
    page = await ctx.api.get(f"{API}/work-orders", params)
    out = ToolOutput({"total": page["total"], "work_orders": []})
    for w in page["items"]:
        out.data["work_orders"].append(
            {
                "ref": f"WO-{w['number']}",
                "tag": w["machine_tag"],
                "title": text(w["title"], 160),
                "priority": w["priority"],
                "status": w["status"],
                "source": w["source"],
                "assignee": w["assignee"]["name"] if w["assignee"] else None,
                "due_at": w["due_at"],
                "overdue": w["overdue"],
                "created_at": w["created_at"],
            }
        )
        out.sources.append(
            Source(
                "work_order",
                w["id"],
                f"WO-{w['number']} {text(w['title'], 80)}",
                f"/maintenance/{w['id']}",
                w["created_at"],
            )
        )
        if ref := await ctx.machine_by_id(w["asset_id"]):
            if ref.site_id:
                out.site_ids.add(ref.site_id)
    return out


async def get_maintenance_recommendations(ctx: ToolContext, a: MaintenanceArgs) -> ToolOutput:
    """Predictive-maintenance recommendations (M7, from the models) and open operational
    recommendations (M9, from analytics), each with its evidence."""
    params: dict[str, Any] = {}
    if a.machine:
        params["machine_id"] = (await ctx.machine(a.machine)).id
    if a.site:
        params["site_id"] = ctx.site(a.site)
    model_recs = await ctx.api.get(f"{API}/maintenance/recommendations", params)
    ops = await ctx.api.get(
        f"{API}/analytics/recommendations", {**params, "status": ["new", "accepted"], "limit": 50}
    )
    out = ToolOutput({"predictive": [], "operational": []})
    for r in model_recs[:20]:
        out.data["predictive"].append(
            {
                "key": r["key"],
                "tag": r["machine_tag"],
                "kind": r["kind"],
                "title": text(r["title"], 160),
                "issue": text(r["issue"]),
                "recommended_action": text(r["recommended_action"]),
                "priority": r["priority"],
                "due_at": r["due_at"],
                "evidence": {k: v for k, v in list(r["evidence"].items())[:8]},
                "simulated": r["simulated"],
                "has_open_work_order": False,  # the endpoint excludes ones with an open order
            }
        )
        out.sources.append(
            Source(
                "machine",
                r["asset_id"],
                f"{r['machine_tag']} ({r['kind']})",
                machine_link(r["asset_id"], "predictions"),
            )
        )
        if ref := await ctx.machine_by_id(r["asset_id"]):
            if ref.site_id:
                out.site_ids.add(ref.site_id)
    for r in ops["items"][:20]:
        out.data["operational"].append(
            {
                "ref": f"AR-{r['number']}",
                "tag": r["tag"],
                "kind": r["kind"],
                "title": text(r["title"], 160),
                "action": text(r["action"]),
                "severity": r["severity"],
                "impact": r["impact"],
                "confidence": r["confidence"],
                "evidence": text(r["impact_detail"]),
                "status": r["status"],
                "work_order": f"WO-{r['work_order']['number']}" if r["work_order"] else None,
                "simulated": r["simulated"],
                "last_detected_at": r["last_detected_at"],
            }
        )
        out.sources.append(
            Source(
                "recommendation",
                r["id"],
                f"AR-{r['number']} {r['tag']}",
                "/analytics?tab=insights",
                r["last_detected_at"],
            )
        )
        out.site_ids.add(r["site_id"])
    if not model_recs and not ops["items"]:
        out.data["note"] = "No open maintenance recommendations for these machines."
    return out


async def get_fleet_overview(ctx: ToolContext, a: FleetArgs) -> ToolOutput:
    params: dict[str, Any] = {
        "start": (ctx.now - timedelta(days=a.days)).isoformat(),
        "end": ctx.now.isoformat(),
    }
    if a.site:
        params["site_id"] = [ctx.site(a.site)]
    f = await ctx.api.get(f"{API}/fleet/overview", params)
    data = {
        "window": {"start": f["start"], "end": f["end"]},
        "totals": f["totals"],
        "sites": [
            {
                "code": s["code"],
                "name": text(s["name"], 80),
                "machines": s["machines"],
                "by_state": s["machines_by_state"],
                "mean_health_pct": rnd(s["health"]["mean_health_pct"], 1),
                "max_failure_risk": rnd(s["risk"]["max_failure_risk"], 3),
                "riskiest_machine": s["risk"]["riskiest_machine"],
                "energy_kwh": rnd(s["energy"]["energy_kwh"], 1),
                "utilization_pct": rnd(s["energy"]["utilization_pct"], 1),
                "active_alerts": s["active_alerts_total"],
                "open_incidents": s["open_incidents"],
                "overdue_work_orders": s["overdue_work_orders"],
                "data_source": s["data_source"],
            }
            for s in f["sites"]
        ],
        "unavailable": [
            {"metric": u["metric"], "reason": text(u["reason"], 160)} for u in f["unavailable"]
        ],
    }
    out = ToolOutput(
        data, [Source("fleet", "overview", "Fleet overview", "/fleet", f["generated_at"])]
    )
    out.site_ids = {s["site_id"] for s in f["sites"]}
    return out


async def get_energy(ctx: ToolContext, a: RangeArgs) -> ToolOutput:
    params, _ = await _range_params(ctx, a)
    rep = await ctx.api.get(f"{API}/analytics/energy", params)
    t = rep["totals"]
    data = {
        "scope": _scope(rep),
        "totals": {
            k: t.get(k)
            for k in ("energy_kwh", "avg_power_kw", "peak_power_kw", "coverage_pct", "data_source")
        },
        "by_site": [
            {
                "site": s["code"],
                "energy_kwh": s["energy_kwh"],
                "share_pct": s["share_pct"],
                "machines": s["machines"],
                "coverage_pct": s.get("coverage_pct"),
                "data_source": s.get("data_source"),
            }
            for s in rep["by_site"]
        ],
        "top_machines": [
            {
                "tag": m["tag"],
                "site": m["site_code"],
                "energy_kwh": m["energy_kwh"],
                "avg_power_kw": m["avg_power_kw"],
                "kwh_per_running_hour": m["kwh_per_running_hour"],
                "coverage_pct": m.get("coverage_pct"),
                "data_source": m["data_source"],
            }
            for m in sorted(rep["by_machine"], key=lambda m: m["energy_kwh"] or 0, reverse=True)[
                :10
            ]
        ],
        "series": [
            {"start": p["start"], "energy_kwh": p["energy_kwh"]} for p in rep["series"][-40:]
        ],
        "peak_hours": rep.get("peak_hours", [])[:5],
        "assumptions": [text(x, 200) for x in rep["assumptions"][:3]],
    }
    out = ToolOutput(
        data,
        [
            Source(
                "analytics",
                "energy",
                "Energy analytics",
                _analytics_link(rep["scope"], "energy"),
                rep["scope"].get("data_through"),
            )
        ],
    )
    out.site_ids = {s["id"] for s in rep["by_site"]}
    return out


async def get_operations(ctx: ToolContext, a: RangeArgs) -> ToolOutput:
    params, _ = await _range_params(ctx, a)
    rep = await ctx.api.get(f"{API}/analytics/operations", {**params, "limit": 100})
    data = {
        "scope": _scope(rep),
        "totals": rep["totals"],
        "reliability": rep["reliability"],
        "by_site": [
            {
                "site": s["code"],
                **{
                    k: s["figures"].get(k)
                    for k in (
                        "availability_pct",
                        "utilization_pct",
                        "downtime_hours",
                        "abnormal_hours",
                    )
                },
                "failures": s["reliability"]["failures"],
            }
            for s in rep["by_site"]
        ],
        "most_downtime": [
            {
                "tag": m["tag"],
                "site": m["site_code"],
                "availability_pct": m["figures"]["availability_pct"],
                "downtime_hours": m["figures"]["downtime_hours"],
                "degradation_end": m["health"]["degradation_end"],
                "failures": m["reliability"]["failures"],
            }
            for m in sorted(
                rep["by_machine"], key=lambda m: m["figures"]["downtime_hours"] or 0, reverse=True
            )[:10]
        ],
        "assumptions": [text(x, 200) for x in rep["assumptions"][:3]],
    }
    out = ToolOutput(
        data,
        [
            Source(
                "analytics",
                "operations",
                "Operations analytics",
                _analytics_link(rep["scope"], "operations"),
                rep["scope"].get("data_through"),
            )
        ],
    )
    out.site_ids = {s["id"] for s in rep["by_site"]}
    return out


async def get_insights(ctx: ToolContext, a: InsightArgs) -> ToolOutput:
    params, site_ids = await _range_params(ctx, a)
    params["baseline_days"] = a.baseline_days
    rep = await ctx.api.get(f"{API}/analytics/insights", params)
    data = {
        "baseline_days": rep["baseline_days"],
        "insights": [
            {
                "tag": i.get("tag"),
                "kind": i["kind"],
                "severity": i["severity"],
                "confidence": i["confidence"],
                "title": text(i["title"], 160),
                "explanation": text(i["explanation"], 400),
                "simulated": i["simulated"],
                "already_alerted": i["already_alerted"],
            }
            for i in rep["insights"][:15]
        ],
        "checked": rep.get("checked"),
        "skipped": rep.get("skipped", [])[:10],
    }
    out = ToolOutput(
        data, [Source("analytics", "insights", "Analytics insights", "/analytics?tab=insights")]
    )
    out.site_ids = site_ids or {str(s) for s in ctx.access.site_ids}
    return out


CHART_SOURCE = {
    ChartMetric.ENERGY: "energy",
    ChartMetric.AVG_POWER: "energy",
    ChartMetric.AVAILABILITY: "operations",
    ChartMetric.UTILIZATION: "operations",
    ChartMetric.DOWNTIME: "operations",
    ChartMetric.ABNORMAL: "operations",
    ChartMetric.DEGRADATION: "operations",
    ChartMetric.FAILURES: "operations",
}
CHART_LABEL = {
    ChartMetric.ENERGY: ("Energy", "kWh"),
    ChartMetric.AVG_POWER: ("Average power", "kW"),
    ChartMetric.AVAILABILITY: ("Availability", "%"),
    ChartMetric.UTILIZATION: ("Utilisation", "%"),
    ChartMetric.DOWNTIME: ("Downtime", "h"),
    ChartMetric.ABNORMAL: ("Time outside limits", "h"),
    ChartMetric.DEGRADATION: ("Mean degradation", ""),
    ChartMetric.FAILURES: ("Failures", ""),
}


def _metric_value(row: dict[str, Any], metric: ChartMetric, source: str) -> Any:
    if source == "energy":
        return row.get(metric.value)
    figures = row.get("figures", row)
    if metric is ChartMetric.FAILURES:
        rel = row.get("reliability")
        return rel["failures"] if rel else row.get("failures")
    if metric is ChartMetric.DEGRADATION:
        health = row.get("health")
        return health["degradation_end"] if health else row.get("avg_degradation")
    return figures.get(metric.value)


async def make_chart(ctx: ToolContext, a: ChartArgs) -> ToolOutput:
    """A chart from the existing analytics endpoints (no second analytics engine)."""
    params, _ = await _range_params(ctx, a)
    source = CHART_SOURCE[a.metric]
    rep = await ctx.api.get(f"{API}/analytics/{source}", {**params, "limit": 100})
    label, unit = CHART_LABEL[a.metric]
    if a.group_by == "period":
        rows = [
            {"x": p["start"], "value": _metric_value(p, a.metric, source)} for p in rep["series"]
        ]
        kind = (
            "bar"
            if a.metric
            in (
                ChartMetric.ENERGY,
                ChartMetric.DOWNTIME,
                ChartMetric.FAILURES,
                ChartMetric.ABNORMAL,
            )
            else "line"
        )
    elif a.group_by == "site":
        rows = [
            {"x": s["code"], "value": _metric_value(s, a.metric, source)} for s in rep["by_site"]
        ]
        kind = "bar"
    else:
        machines = rep["by_machine"]
        rows = [{"x": m["tag"], "value": _metric_value(m, a.metric, source)} for m in machines]
        rows.sort(key=lambda r: r["value"] if r["value"] is not None else -1, reverse=True)
        rows = rows[:20]
        kind = "bar"
    values = [r["value"] for r in rows if r["value"] is not None]
    scope = _scope(rep)
    data_source = (rep.get("totals") or {}).get("data_source")
    chart = {
        "kind": kind,
        "title": f"{label} by {a.group_by}",
        "metric": a.metric.value,
        "label": label,
        "unit": unit,
        "group_by": a.group_by,
        "granularity": scope["granularity"],
        "timezone": scope["timezone"],
        "rows": rows,
        "scope": scope,
        "data_source": data_source,
        "link": _analytics_link(rep["scope"], source),
    }
    summary = {
        "chart": chart["title"],
        "unit": unit,
        "points": len(rows),
        "points_with_data": len(values),
        "min": rnd(min(values)) if values else None,
        "max": rnd(max(values)) if values else None,
        "total": rnd(sum(values))
        if values
        and a.metric
        in (ChartMetric.ENERGY, ChartMetric.DOWNTIME, ChartMetric.FAILURES, ChartMetric.ABNORMAL)
        else None,
        "rows": rows[:40],
        "scope": scope,
        "data_source": data_source,
    }
    out = ToolOutput(
        summary,
        [
            Source(
                "analytics",
                f"chart:{a.metric.value}",
                chart["title"],
                chart["link"],
                scope.get("data_through"),
            )
        ],
        chart=chart,
    )
    out.site_ids = {s["id"] for s in rep["by_site"]}
    return out


async def get_simulation_recommendations(ctx: ToolContext, a: SimulationArgs) -> ToolOutput:
    m = await ctx.machine(a.machine)
    rec = await ctx.api.get(
        f"{API}/simulations/machines/{m.id}/recommendations", {"demand_pct": a.demand_pct}
    )
    data = {
        "tag": m.tag,
        "simulated": True,
        "physical_control": rec["physical_control"],
        "note": text(rec["note"], 300),
        "demand_pct": rec["demand_pct"],
        "context": {
            k: rec["context"].get(k)
            for k in ("current", "current_source", "reading_at", "start_health", "health_source")
        },
        "items": [
            {k: v for k, v in item.items() if not isinstance(v, (list, dict))}
            for item in rec["items"][:5]
        ],
        "weighted_gain_pct": rec["weighted_gain_pct"],
        "model_version": rec["model_version"],
    }
    return ToolOutput(
        data,
        [
            Source(
                "simulation",
                m.id,
                f"{m.tag} simulation (simulated)",
                "/simulation",
                rec["context"].get("reading_at"),
            )
        ],
        {m.site_id} if m.site_id else set(),
    )


async def compare_optimization(ctx: ToolContext, a: OptimizationArgs) -> ToolOutput:
    body: dict[str, Any] = {
        "weights": {
            "energy": a.energy,
            "health": a.health,
            "efficiency": a.efficiency,
            "risk": a.risk,
        },
        "machine_ids": [(await ctx.machine(x)).id for x in a.machine or []],
    }
    if a.site:
        body["site_id"] = ctx.site(a.site)
    if not body["machine_ids"] and "site_id" not in body:
        raise ToolError("Choose a site or up to 12 machines")
    rep = await ctx.api.post(f"{API}/analytics/optimization", body)
    data = {
        "simulated": True,
        "physical_control": "disabled — nothing is sent to any machine",
        "simulated_totals": rep["simulated_totals"],
        "measured_totals": rep["measured_totals"],
        "machines": [
            {
                "tag": m["tag"],
                "status": m["status"],
                "recommend_change": m.get("recommend_change"),
                "baseline_point": m.get("baseline_point"),
                "optimized_point": m.get("optimized_point"),
                "change_pct": m.get("change_pct"),
                "measured_avg_power_kw": m.get("measured_avg_power_kw"),
                "detail": text(m.get("detail"), 160),
            }
            for m in rep["machines"]
        ],
        "constraints": rep["constraints"],
        "assumptions": [text(x, 200) for x in rep["assumptions"][:4]],
    }
    out = ToolOutput(
        data,
        [
            Source(
                "simulation",
                "optimization",
                "Baseline vs optimised (simulated)",
                "/analytics?tab=optimization",
            )
        ],
    )
    for m in rep["machines"]:
        if ref := await ctx.machine_by_id(m["machine_id"]):
            if ref.site_id:
                out.site_ids.add(ref.site_id)
    return out


async def get_machine_timeline(ctx: ToolContext, a: TimelineArgs) -> ToolOutput:
    m = await ctx.machine(a.machine)
    page = await ctx.api.get(f"{API}/operations/machines/{m.id}/timeline", {"limit": a.limit})
    data = {
        "tag": m.tag,
        "total": page["total"],
        "events": [
            {
                "at": e["at"],
                "kind": e["kind"],
                "title": text(e["title"], 160),
                "detail": text(e["detail"], 200),
                "severity": e["severity"],
                "status": e["status"],
            }
            for e in page["items"]
        ],
    }
    return ToolOutput(data, [machine_source(m)], {m.site_id} if m.site_id else set())


async def propose_work_order(ctx: ToolContext, a: ProposeWorkOrderArgs) -> ToolOutput:
    """Validates a work-order draft for the user to confirm. It creates nothing."""
    m = await ctx.machine(a.machine)
    site_id = uuid.UUID(m.site_id) if m.site_id else None
    allowed = site_id is not None and ctx.access.can(Permission.WORK_ORDERS_MANAGE, site_id)
    open_orders = await ctx.api.get(
        f"{API}/work-orders", {"machine_id": m.id, "open": True, "limit": 20}
    )
    existing = [
        {
            "ref": f"WO-{w['number']}",
            "id": w["id"],
            "title": text(w["title"], 120),
            "status": w["status"],
            "priority": w["priority"],
        }
        for w in open_orders["items"]
    ]
    incident_id = await _incident_id(ctx, a.incident) if a.incident else None
    body: dict[str, Any] = {
        "asset_id": m.id,
        "title": a.title,
        "issue": a.issue,
        "recommended_action": a.recommended_action,
        "priority": a.priority.value,
        "due_at": (ctx.now + timedelta(hours=a.due_in_hours)).isoformat()
        if a.due_in_hours
        else None,
        "incident_id": incident_id,
        "recommendation_key": a.recommendation_key,
    }
    action = {
        "type": "create_work_order",
        "machine_tag": m.tag,
        "site_id": m.site_id,
        "body": body,
        "allowed": allowed,
        "existing_open": existing,
        "requires_confirmation": True,
    }
    data = {
        "draft_ready": allowed,
        "created": False,
        "note": (
            "Draft prepared. Nothing has been created: the user must review and confirm it."
            if allowed
            else "Your role cannot create work orders on this site; the draft is for reference."
        ),
        "machine": m.tag,
        "existing_open_work_orders": existing,
    }
    return ToolOutput(data, [machine_source(m)], {m.site_id} if m.site_id else set(), action=action)


# --- registry ------------------------------------------------------------------------------


Executor = Callable[[ToolContext, Any], Awaitable[ToolOutput]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args: type[Args]
    run: Executor

    def spec(self) -> ToolSpec:
        schema = self.args.model_json_schema()
        schema.pop("title", None)
        return ToolSpec(self.name, self.description, schema)


TOOLS: dict[str, Tool] = {
    t.name: t
    for t in [
        Tool(
            "list_machines",
            "List the machines the user can access, with current state, "
            "state reasons and latest sensor values. Filter by site, type or state.",
            ListMachinesArgs,
            list_machines,
        ),
        Tool(
            "get_machine_status",
            "Current state, reasons, latest readings, data age and "
            "operating limits of one machine.",
            MachineArgs,
            get_machine_status,
        ),
        Tool(
            "get_sensor_trend",
            "Statistics of a machine's sensor readings over the last N "
            "hours (first, last, min, max, mean, change, time of maximum, points above the "
            "warning limit). Use for 'why is vibration abnormal' or recent behaviour.",
            SensorTrendArgs,
            get_sensor_trend,
        ),
        Tool(
            "get_failure_risk",
            "Predictive-model outputs. With a machine: health score, "
            "failure risk, remaining useful life and the prediction's confidence and age. "
            "Without: machines ranked by failure risk (optionally for one site).",
            RiskArgs,
            get_failure_risk,
        ),
        Tool(
            "get_health_change",
            "How a machine's model-predicted degradation and failure "
            "risk changed over the last N hours (first vs latest prediction).",
            HealthChangeArgs,
            get_health_change,
        ),
        Tool(
            "get_anomalies",
            "Anomaly-detection episodes (severity, status, top contributing "
            "sensors, reasons) for a machine or site over the last N hours.",
            AnomalyArgs,
            get_anomalies,
        ),
        Tool(
            "list_alerts",
            "Alerts (active by default) with rule, severity, timing and any linked incident.",
            AlertArgs,
            list_alerts,
        ),
        Tool(
            "list_incidents",
            "Incidents, newest first. Filter by open/closed, severity, "
            "machine, site, and opened in the last N hours.",
            IncidentListArgs,
            list_incidents,
        ),
        Tool(
            "get_incident",
            "One incident (by id or INC-number) with its alerts, work orders and recent events.",
            IncidentArgs,
            get_incident,
        ),
        Tool(
            "list_work_orders",
            "Maintenance work orders (open by default), soonest due first, with overdue flags.",
            WorkOrderArgs,
            list_work_orders,
        ),
        Tool(
            "get_maintenance_recommendations",
            "Maintenance the models and analytics "
            "recommend now, with evidence: predictive-maintenance recommendations (no open "
            "work order yet) and open operational recommendations.",
            MaintenanceArgs,
            get_maintenance_recommendations,
        ),
        Tool(
            "get_fleet_overview",
            "Per-site comparison over the last N days: machines by "
            "state, health, failure risk, energy, utilisation, alerts, incidents, work "
            "orders.",
            FleetArgs,
            get_fleet_overview,
        ),
        Tool(
            "get_energy_analytics",
            "Energy from stored telemetry for a range: totals, per "
            "site, top machines, series and peak hours, with coverage and data source.",
            RangeArgs,
            get_energy,
        ),
        Tool(
            "get_operations_analytics",
            "Availability, utilisation, downtime, failures, "
            "MTBF/MTTR and machines with the most downtime for a range.",
            RangeArgs,
            get_operations,
        ),
        Tool(
            "get_analytics_insights",
            "Conditions that changed against a baseline (energy at "
            "the same load, availability, time outside limits, degradation, anomalies), each "
            "explained.",
            InsightArgs,
            get_insights,
        ),
        Tool(
            "make_chart",
            "Build a chart the user will see, from the analytics endpoints: a "
            "metric over time (group_by=period) or compared across sites or machines.",
            ChartArgs,
            make_chart,
        ),
        Tool(
            "get_simulation_recommendations",
            "Digital-twin (simulated) operating-point "
            "recommendations for one machine. Results are simulated, never applied.",
            SimulationArgs,
            get_simulation_recommendations,
        ),
        Tool(
            "compare_optimization",
            "Simulated baseline vs optimised operating points for a "
            "site or up to 12 machines, beside measured power. Nothing is applied.",
            OptimizationArgs,
            compare_optimization,
        ),
        Tool(
            "get_machine_timeline",
            "A machine's recent alerts, incidents and work orders "
            "with status changes, newest first.",
            TimelineArgs,
            get_machine_timeline,
        ),
        Tool(
            "propose_work_order",
            "Prepare a work-order draft for the user to review and "
            "confirm. It does NOT create anything; the user confirms in the interface.",
            ProposeWorkOrderArgs,
            propose_work_order,
        ),
    ]
}


@dataclass
class ToolRun:
    name: str
    input: dict[str, Any]
    ok: bool
    output: ToolOutput | None
    error: str | None
    duration_ms: int

    def record(self) -> dict[str, Any]:
        """What is stored with the message (no record contents, only what ran)."""
        return {
            "name": self.name,
            "input": self.input,
            "ok": self.ok,
            "error": self.error,
            "duration_ms": self.duration_ms,
            "records": len(self.output.sources) if self.output else 0,
        }


async def run_tool(ctx: ToolContext, name: str, raw_input: Any) -> ToolRun:
    """Validate the arguments and run one tool. Never raises: failures come back as a
    ToolRun with ``ok=False`` and a message safe to show."""
    started = time.perf_counter()
    safe_input = raw_input if isinstance(raw_input, dict) else {"_raw": str(raw_input)[:200]}

    def done(ok: bool, output: ToolOutput | None, error: str | None) -> ToolRun:
        ms = int((time.perf_counter() - started) * 1000)
        logger.info("copilot tool %s ok=%s %dms", name, ok, ms)
        return ToolRun(name, safe_input, ok, output, error, ms)

    tool = TOOLS.get(name)
    if tool is None:
        return done(False, None, f"Unknown tool {text(name, 40)!r}")
    try:
        args = tool.args.model_validate(raw_input)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'input'}: {e['msg']}" for e in exc.errors()[:5]
        )
        return done(False, None, f"Invalid arguments: {problems}")
    try:
        output = await tool.run(ctx, args)
    except ToolError as exc:
        return done(False, None, str(exc))
    except Exception:  # a tool bug must not break the conversation
        logger.exception("copilot tool %s failed", name)
        return done(False, None, "The tool failed unexpectedly")
    return done(True, output, None)

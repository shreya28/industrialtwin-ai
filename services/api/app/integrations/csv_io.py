"""CSV import of machine and sensor metadata, and CSV exports (milestone 11).

Import is create-only and two-step:

1. *Preview* validates every row with the same schemas and rules as the API
   (``AssetCreate``/``SensorCreate``, threshold ordering, site permissions) and reports what
   would happen per row: ``create``, ``unchanged`` (already exists with identical values),
   ``conflict`` (exists with different values: skipped, never overwritten) or ``error``.
2. *Commit* repeats the same plan and creates the ``create`` rows in one transaction. It is
   refused when any row has an error, so a file is never half-imported. Nothing is ever
   updated or deleted.

Machine and sensor exports use the import columns, so an export re-imports as ``unchanged``.
"""

import csv
import io
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ValidationError
from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.export import FORMULA_START, to_csv
from app.api.access import Access
from app.auth.permissions import Permission
from app.models import (
    Alert,
    Asset,
    EnvironmentReading,
    Incident,
    Sensor,
    Site,
    WorkOrder,
)
from app.operations.audit import audit
from app.schemas.asset import AssetCreate
from app.schemas.sensor import SensorCreate

MAX_BYTES = 1_000_000
MAX_ROWS = 2_000
EXPORT_LIMIT = 50_000

ImportKind = Literal["machines", "sensors"]
Action = Literal["create", "unchanged", "conflict", "error"]

MACHINE_COLUMNS = (
    "site_code",
    "tag",
    "name",
    "asset_type",
    "status",
    "manufacturer",
    "model",
    "serial_number",
    "rated_power_kw",
    "rated_speed_rpm",
    "commissioned_on",
)
MACHINE_REQUIRED = frozenset({"site_code", "tag", "name", "asset_type"})
SENSOR_COLUMNS = (
    "site_code",
    "machine_tag",
    "tag",
    "name",
    "sensor_type",
    "unit",
    "sampling_rate_hz",
    "mount_point",
    "is_active",
    "warn_low",
    "alarm_low",
    "warn_high",
    "alarm_high",
)
SENSOR_REQUIRED = frozenset(
    {"site_code", "machine_tag", "tag", "name", "sensor_type", "unit", "sampling_rate_hz"}
)
COLUMNS: dict[ImportKind, tuple[str, ...]] = {
    "machines": MACHINE_COLUMNS,
    "sensors": SENSOR_COLUMNS,
}
REQUIRED: dict[ImportKind, frozenset[str]] = {
    "machines": MACHINE_REQUIRED,
    "sensors": SENSOR_REQUIRED,
}


class CsvFormatError(ValueError):
    """The file as a whole cannot be read (size, encoding, header)."""


@dataclass
class RowResult:
    line: int  # line number in the file (the header is line 1)
    key: str
    action: Action
    errors: list[str] = field(default_factory=list)
    differences: list[str] = field(default_factory=list)
    values: dict[str, Any] = field(default_factory=dict)
    create: Any = None  # the validated model to create (not serialised)
    site_id: uuid.UUID | None = None

    def out(self) -> dict[str, Any]:
        return {
            "line": self.line,
            "key": self.key,
            "action": self.action,
            "errors": self.errors,
            "differences": self.differences,
        }


@dataclass
class Plan:
    kind: ImportKind
    rows: list[RowResult]

    def counts(self) -> dict[str, int]:
        out = {"create": 0, "unchanged": 0, "conflict": 0, "error": 0}
        for r in self.rows:
            out[r.action] += 1
        return out

    @property
    def has_errors(self) -> bool:
        return any(r.action == "error" for r in self.rows)

    def out(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "counts": self.counts(),
            "rows": [r.out() for r in self.rows],
        }


def template(kind: ImportKind) -> str:
    return to_csv(COLUMNS[kind], [])


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    # Undo the formula guard our own exports add, so exports re-import unchanged.
    if len(value) > 1 and value[0] == "'" and value[1] in FORMULA_START:
        value = value[1:]
    return value


def read_rows(text: str, kind: ImportKind) -> list[tuple[int, dict[str, str | None]]]:
    if len(text.encode()) > MAX_BYTES:
        raise CsvFormatError("file is larger than 1 MB")
    text = text.removeprefix("﻿")
    reader = csv.DictReader(io.StringIO(text))
    header = [h.strip() for h in (reader.fieldnames or [])]
    if not header:
        raise CsvFormatError("the file is empty")
    reader.fieldnames = header
    unknown = [h for h in header if h not in COLUMNS[kind]]
    missing = sorted(REQUIRED[kind] - set(header))
    if unknown:
        raise CsvFormatError(f"unknown columns: {', '.join(unknown)}")
    if missing:
        raise CsvFormatError(f"missing columns: {', '.join(missing)}")
    if len(set(header)) != len(header):
        raise CsvFormatError("duplicate column names")
    rows: list[tuple[int, dict[str, str | None]]] = []
    try:
        for record in reader:
            if None in record:  # more cells than headers
                rows.append((reader.line_num, {"__extra__": "x"}))
                continue
            cleaned = {k: _clean(v) for k, v in record.items()}
            if all(v is None for v in cleaned.values()):
                continue  # blank line
            rows.append((reader.line_num, cleaned))
            if len(rows) > MAX_ROWS:
                raise CsvFormatError(f"more than {MAX_ROWS} rows; split the file")
    except csv.Error as exc:
        raise CsvFormatError(f"malformed CSV: {exc}") from None
    if not rows:
        raise CsvFormatError("no data rows")
    return rows


def _errors(exc: ValidationError) -> list[str]:
    out = []
    for e in exc.errors()[:5]:
        loc = ".".join(str(p) for p in e["loc"] if p != "__root__")
        msg = str(e["msg"]).removeprefix("Value error, ")
        out.append(f"{loc}: {msg}" if loc else msg)
    return out


def _compare(model: BaseModel, existing: Any, skip: set[str]) -> list[str]:
    diffs = []
    for name, value in model.model_dump().items():
        if name in skip:
            continue
        current = getattr(existing, name)
        current = getattr(current, "value", current)
        value = getattr(value, "value", value)
        if isinstance(current, float) or isinstance(value, float):
            same = (
                current is not None
                and value is not None
                and abs(float(current) - float(value)) < 1e-9
            )
            same = same or (current is None and value is None)
        else:
            same = current == value
        if not same:
            diffs.append(name)
    return diffs


def _site_for(access: Access, code: str | None) -> tuple[uuid.UUID | None, str | None]:
    """The visible, writable site with this code that the caller may configure."""
    if not code:
        return None, "site_code is required"
    site = next((s for s in access.sites.values() if s.code == code), None)
    if site is None:
        return None, f"site {code} not found"
    if not access.can(Permission.MACHINES_CONFIGURE, site.id):
        return None, f"you cannot configure machines at site {code}"
    if site.archived:
        return None, f"site {code} is archived"
    return site.id, None


async def plan_machines(
    session: AsyncSession, access: Access, rows: list[tuple[int, dict[str, str | None]]]
) -> Plan:
    results: list[RowResult] = []
    seen: dict[tuple[uuid.UUID, str], int] = {}
    for line, raw in rows:
        key = f"{raw.get('site_code') or '?'}/{raw.get('tag') or '?'}"
        result = RowResult(line, key, "error", values=raw)
        results.append(result)
        if "__extra__" in raw:
            result.errors.append("row has more cells than the header")
            continue
        site_id, problem = _site_for(access, raw.get("site_code"))
        if problem:
            result.errors.append(problem)
            continue
        assert site_id is not None
        fields = {k: v for k, v in raw.items() if k != "site_code" and v is not None}
        try:
            model = AssetCreate(site_id=site_id, **fields)
        except ValidationError as exc:
            result.errors.extend(_errors(exc))
            continue
        dup = seen.get((site_id, model.tag))
        if dup is not None:
            result.errors.append(f"same machine as line {dup}")
            continue
        seen[(site_id, model.tag)] = line
        result.action, result.create, result.site_id = "create", model, site_id

    pending = [r for r in results if r.action == "create"]
    if pending:
        keys = [(r.create.site_id, r.create.tag) for r in pending]
        existing = {
            (a.site_id, a.tag): a
            for a in await session.scalars(
                select(Asset).where(tuple_(Asset.site_id, Asset.tag).in_(keys))
            )
        }
        for r in pending:
            found = existing.get((r.create.site_id, r.create.tag))
            if found is not None:
                r.differences = _compare(r.create, found, {"site_id"})
                r.action = "conflict" if r.differences else "unchanged"
    return Plan("machines", results)


async def plan_sensors(
    session: AsyncSession, access: Access, rows: list[tuple[int, dict[str, str | None]]]
) -> Plan:
    results: list[RowResult] = []
    wanted: set[tuple[uuid.UUID, str]] = set()
    staged: list[tuple[RowResult, uuid.UUID, dict[str, str | None]]] = []
    for line, raw in rows:
        key = (
            f"{raw.get('site_code') or '?'}/{raw.get('machine_tag') or '?'}/{raw.get('tag') or '?'}"
        )
        result = RowResult(line, key, "error", values=raw)
        results.append(result)
        if "__extra__" in raw:
            result.errors.append("row has more cells than the header")
            continue
        site_id, problem = _site_for(access, raw.get("site_code"))
        if problem:
            result.errors.append(problem)
            continue
        assert site_id is not None
        if not raw.get("machine_tag"):
            result.errors.append("machine_tag is required")
            continue
        wanted.add((site_id, raw["machine_tag"] or ""))
        staged.append((result, site_id, raw))

    assets = {
        (a.site_id, a.tag): a
        for a in (
            await session.scalars(
                select(Asset).where(tuple_(Asset.site_id, Asset.tag).in_(list(wanted)))
            )
            if wanted
            else []
        )
    }
    seen: dict[tuple[uuid.UUID, str], int] = {}
    for result, site_id, raw in staged:
        asset = assets.get((site_id, raw.get("machine_tag") or ""))
        if asset is None:
            result.errors.append(
                f"machine {raw.get('machine_tag')} not found at site {raw.get('site_code')}"
            )
            continue
        fields = {
            k: v for k, v in raw.items() if k not in ("site_code", "machine_tag") and v is not None
        }
        try:
            model = SensorCreate(asset_id=asset.id, **fields)
        except ValidationError as exc:
            result.errors.extend(_errors(exc))
            continue
        dup = seen.get((asset.id, model.tag))
        if dup is not None:
            result.errors.append(f"same sensor as line {dup}")
            continue
        seen[(asset.id, model.tag)] = result.line
        result.action, result.create, result.site_id = "create", model, site_id

    pending = [r for r in results if r.action == "create"]
    if pending:
        keys = [(r.create.asset_id, r.create.tag) for r in pending]
        existing = {
            (s.asset_id, s.tag): s
            for s in await session.scalars(
                select(Sensor).where(tuple_(Sensor.asset_id, Sensor.tag).in_(keys))
            )
        }
        for r in pending:
            found = existing.get((r.create.asset_id, r.create.tag))
            if found is not None:
                r.differences = _compare(r.create, found, {"asset_id"})
                r.action = "conflict" if r.differences else "unchanged"
    return Plan("sensors", results)


async def plan(session: AsyncSession, access: Access, kind: ImportKind, text: str) -> Plan:
    rows = read_rows(text, kind)
    if kind == "machines":
        return await plan_machines(session, access, rows)
    return await plan_sensors(session, access, rows)


def apply(session: AsyncSession, access: Access, result: Plan) -> list[uuid.UUID]:
    """Add the planned creations to the session (with audit entries); caller commits."""
    created: list[uuid.UUID] = []
    for r in result.rows:
        if r.action != "create":
            continue
        new_id = uuid.uuid4()
        if result.kind == "machines":
            session.add(Asset(id=new_id, **r.create.model_dump()))
            audit(
                session,
                action="asset.created",
                entity_type="asset",
                entity_id=new_id,
                actor_id=access.user.id,
                site_id=r.site_id,
                organization_id=access.organization.id,
                tag=r.create.tag,
                asset_type=r.create.asset_type,
                via="csv_import",
            )
        else:
            session.add(Sensor(id=new_id, **r.create.model_dump()))
            audit(
                session,
                action="sensor.created",
                entity_type="sensor",
                entity_id=new_id,
                actor_id=access.user.id,
                site_id=r.site_id,
                organization_id=access.organization.id,
                tag=r.create.tag,
                via="csv_import",
            )
        created.append(new_id)
    return created


# --- exports ------------------------------------------------------------------------------

ExportKind = Literal["machines", "sensors", "alerts", "incidents", "work_orders", "environment"]


def _d(value: date | datetime | None) -> Any:
    return value.isoformat() if value is not None else None


async def export_rows(
    session: AsyncSession,
    kind: ExportKind,
    site_ids: frozenset[uuid.UUID],
    since: datetime | None,
    until: datetime | None,
) -> tuple[Sequence[str], list[Sequence[Any]]]:
    header: tuple[str, ...]
    sites = select(Site.id, Site.code).where(Site.id.in_(site_ids))
    codes = {sid: code for sid, code in await session.execute(sites)}
    if kind == "machines":
        assets = await session.scalars(
            select(Asset)
            .where(Asset.site_id.in_(site_ids))
            .order_by(Asset.site_id, Asset.tag)
            .limit(EXPORT_LIMIT)
        )
        return MACHINE_COLUMNS, [
            (
                codes[a.site_id],
                a.tag,
                a.name,
                a.asset_type.value,
                a.status.value,
                a.manufacturer,
                a.model,
                a.serial_number,
                a.rated_power_kw,
                a.rated_speed_rpm,
                _d(a.commissioned_on),
            )
            for a in assets
        ]
    if kind == "sensors":
        rows = await session.execute(
            select(Sensor, Asset)
            .join(Asset, Asset.id == Sensor.asset_id)
            .where(Asset.site_id.in_(site_ids))
            .order_by(Asset.site_id, Asset.tag, Sensor.tag)
            .limit(EXPORT_LIMIT)
        )
        return SENSOR_COLUMNS, [
            (
                codes[a.site_id],
                a.tag,
                s.tag,
                s.name,
                s.sensor_type.value,
                s.unit,
                s.sampling_rate_hz,
                s.mount_point,
                s.is_active,
                s.warn_low,
                s.alarm_low,
                s.warn_high,
                s.alarm_high,
            )
            for s, a in rows
        ]
    if kind == "alerts":
        stmt = (
            select(Alert, Asset)
            .join(Asset, Asset.id == Alert.asset_id)
            .where(Asset.site_id.in_(site_ids))
        )
        if since:
            stmt = stmt.where(Alert.last_seen_at >= since)
        if until:
            stmt = stmt.where(Alert.first_seen_at < until)
        alert_rows = await session.execute(stmt.order_by(Alert.first_seen_at).limit(EXPORT_LIMIT))
        header = (
            "id",
            "site_code",
            "machine_tag",
            "rule",
            "severity",
            "status",
            "title",
            "simulated",
            "first_seen_at",
            "last_seen_at",
            "resolved_at",
        )
        return header, [
            (
                str(al.id),
                codes[a.site_id],
                a.tag,
                al.rule.value,
                al.severity.value,
                al.status.value,
                al.title,
                al.simulated,
                _d(al.first_seen_at),
                _d(al.last_seen_at),
                _d(al.resolved_at),
            )
            for al, a in alert_rows
        ]
    if kind == "incidents":
        stmt2 = (
            select(Incident, Asset)
            .join(Asset, Asset.id == Incident.asset_id)
            .where(Asset.site_id.in_(site_ids))
        )
        if since:
            stmt2 = stmt2.where(Incident.updated_at >= since)
        if until:
            stmt2 = stmt2.where(Incident.opened_at < until)
        inc_rows = await session.execute(stmt2.order_by(Incident.number).limit(EXPORT_LIMIT))
        header = (
            "number",
            "site_code",
            "machine_tag",
            "title",
            "severity",
            "status",
            "opened_at",
            "resolved_at",
            "closed_at",
        )
        return header, [
            (
                i.number,
                codes[a.site_id],
                a.tag,
                i.title,
                i.severity.value,
                i.status.value,
                _d(i.opened_at),
                _d(i.resolved_at),
                _d(i.closed_at),
            )
            for i, a in inc_rows
        ]
    if kind == "work_orders":
        stmt3 = (
            select(WorkOrder, Asset)
            .join(Asset, Asset.id == WorkOrder.asset_id)
            .where(Asset.site_id.in_(site_ids))
        )
        if since:
            stmt3 = stmt3.where(WorkOrder.updated_at >= since)
        if until:
            stmt3 = stmt3.where(WorkOrder.created_at < until)
        wo_rows = await session.execute(stmt3.order_by(WorkOrder.number).limit(EXPORT_LIMIT))
        header = (
            "number",
            "site_code",
            "machine_tag",
            "title",
            "priority",
            "status",
            "source",
            "due_at",
            "completed_at",
            "updated_at",
        )
        return header, [
            (
                w.number,
                codes[a.site_id],
                a.tag,
                w.title,
                w.priority.value,
                w.status.value,
                w.source,
                _d(w.due_at),
                _d(w.completed_at),
                _d(w.updated_at),
            )
            for w, a in wo_rows
        ]
    stmt4 = select(EnvironmentReading).where(EnvironmentReading.site_id.in_(site_ids))
    if since:
        stmt4 = stmt4.where(EnvironmentReading.observed_at >= since)
    if until:
        stmt4 = stmt4.where(EnvironmentReading.observed_at < until)
    env = await session.scalars(stmt4.order_by(EnvironmentReading.observed_at).limit(EXPORT_LIMIT))
    header = (
        "site_code",
        "provider",
        "observed_at",
        "temperature_c",
        "relative_humidity_pct",
        "pressure_hpa",
        "wind_speed_ms",
        "precipitation_mm",
        "latitude",
        "longitude",
        "fetched_at",
    )
    return header, [
        (
            codes[e.site_id],
            e.provider,
            _d(e.observed_at),
            e.temperature_c,
            e.relative_humidity_pct,
            e.pressure_hpa,
            e.wind_speed_ms,
            e.precipitation_mm,
            e.latitude,
            e.longitude,
            _d(e.fetched_at),
        )
        for e in env
    ]

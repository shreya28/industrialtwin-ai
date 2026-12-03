import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.access import AccessDep
from app.api.deps import SessionDep
from app.models import MachineState
from app.schemas.telemetry import DashboardOverview, IngestStatsOut, SimulatorSummary, StateCounts
from app.telemetry.queries import machine_rows
from app.telemetry.runtime import TelemetryRuntime, get_runtime

router = APIRouter(prefix="/dashboard", tags=["dashboard"])
RuntimeDep = Annotated[TelemetryRuntime, Depends(get_runtime)]


@router.get("/overview", response_model=DashboardOverview)
async def overview(
    session: SessionDep,
    runtime: RuntimeDep,
    access: AccessDep,
    site_id: uuid.UUID | None = None,
) -> DashboardOverview:
    """Totals for the caller's machines (one site, or all of theirs) from stored states and
    each machine's latest reading."""
    rows = await machine_rows(session, site_ids=access.site_scope(site_id))
    counts = StateCounts()
    for row in rows:
        state = row.effective_state.value
        setattr(counts, state, getattr(counts, state) + 1)

    reporting = [r for r in rows if r.effective_state is not MachineState.OFFLINE and r.latest]
    temps = [
        r.latest.temperature_c for r in reporting if r.latest and r.latest.temperature_c is not None
    ]
    powers = [r.latest.power_kw for r in reporting if r.latest and r.latest.power_kw is not None]

    stats = runtime.ingest.stats
    sim = runtime.simulator.status
    return DashboardOverview(
        generated_at=datetime.now(UTC),
        total_machines=len(rows),
        operational_machines=len(rows) - counts.offline,
        warning_machines=counts.warning,
        critical_machines=counts.critical,
        states=counts,
        average_temperature_c=round(sum(temps) / len(temps), 2) if temps else None,
        total_power_kw=round(sum(powers), 2) if powers else None,
        ingest=IngestStatsOut(
            mqtt_connected=bool(runtime.mqtt and runtime.mqtt.connected),
            received=stats.received,
            stored=stats.stored,
            duplicates=stats.duplicates,
            rejected_invalid=stats.rejected_invalid,
            rejected_unknown_machine=stats.rejected_unknown_machine,
            dropped=stats.dropped_queue_full + stats.dropped_write_failed,
            last_message_at=stats.last_message_at,
            websocket_clients=runtime.hub.subscriber_count,
        ),
        simulator=SimulatorSummary(online=sim.online, running=sim.running) if sim else None,
    )

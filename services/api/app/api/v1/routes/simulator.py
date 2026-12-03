"""Simulator control. Commands travel over MQTT and are confirmed by the simulator.

Errors: 503 simulator/broker unavailable · 504 no acknowledgement in time ·
422 the simulator refused the command (e.g. unknown machine).
"""

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Path, status
from industrialtwin_common.messages import (
    ConfigureCommand,
    ResetCommand,
    ScenarioCommand,
    SimulatorCommand,
    StartCommand,
    StopCommand,
)

from app.api.access import AccessDep
from app.auth.permissions import Permission
from app.schemas.telemetry import ScenarioRequest, SimulatorConfigureRequest, SimulatorStatusOut
from app.telemetry.runtime import RuntimeDep, TelemetryRuntime
from app.telemetry.simulator import (
    SimulatorError,
    SimulatorRejectedError,
    SimulatorTimeoutError,
    SimulatorUnavailableError,
)


def _platform_member(access: AccessDep) -> None:
    """The simulator feeds the platform organization's sites; others have nothing here."""
    if not access.is_platform_org:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "The simulator belongs to the platform organization"
        )


def _platform_admin(access: AccessDep) -> None:
    access.require(Permission.PLATFORM_CONTROL)


router = APIRouter(
    prefix="/simulator", tags=["simulator"], dependencies=[Depends(_platform_member)]
)
CONTROL = [Depends(_platform_admin)]
MachineTag = Annotated[str, Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")]


def _status(runtime: TelemetryRuntime) -> SimulatorStatusOut:
    return SimulatorStatusOut(
        mqtt_connected=bool(runtime.mqtt and runtime.mqtt.connected),
        received_at=runtime.simulator.status_received_at,
        status=runtime.simulator.status,
    )


def _raise(exc: SimulatorError) -> NoReturn:
    code = {
        SimulatorUnavailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
        SimulatorTimeoutError: status.HTTP_504_GATEWAY_TIMEOUT,
        SimulatorRejectedError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    }.get(type(exc), status.HTTP_502_BAD_GATEWAY)
    raise HTTPException(code, str(exc)) from exc


async def _send(runtime: TelemetryRuntime, command: SimulatorCommand) -> SimulatorStatusOut:
    try:
        await runtime.simulator.send(command)
    except SimulatorError as exc:
        _raise(exc)
    return _status(runtime)


@router.get("/status", response_model=SimulatorStatusOut)
async def get_status(runtime: RuntimeDep) -> SimulatorStatusOut:
    """Last status reported by the simulator (null if it has never reported)."""
    return _status(runtime)


@router.post("/start", response_model=SimulatorStatusOut, dependencies=CONTROL)
async def start(runtime: RuntimeDep) -> SimulatorStatusOut:
    return await _send(runtime, StartCommand())


@router.post("/stop", response_model=SimulatorStatusOut, dependencies=CONTROL)
async def stop(runtime: RuntimeDep) -> SimulatorStatusOut:
    return await _send(runtime, StopCommand())


@router.post("/configure", response_model=SimulatorStatusOut, dependencies=CONTROL)
async def configure(body: SimulatorConfigureRequest, runtime: RuntimeDep) -> SimulatorStatusOut:
    if body.model_dump(exclude_none=True) == {}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "nothing to configure")
    # An empty list is meaningful (disable every machine), so test for None explicitly.
    enabled = (
        [m.upper() for m in body.enabled_machines] if body.enabled_machines is not None else None
    )
    command = ConfigureCommand(
        publish_interval_s=body.publish_interval_s,
        time_scale=body.time_scale,
        enabled_machines=enabled,
    )
    return await _send(runtime, command)


@router.post(
    "/machines/{machine_id}/scenario", response_model=SimulatorStatusOut, dependencies=CONTROL
)
async def trigger_scenario(
    machine_id: MachineTag, body: ScenarioRequest, runtime: RuntimeDep
) -> SimulatorStatusOut:
    """Inject a fault scenario into one simulated machine (by its machine id / tag)."""
    command = ScenarioCommand(
        machine_id=machine_id.upper(), scenario=body.scenario, intensity=body.intensity
    )
    return await _send(runtime, command)


@router.post(
    "/machines/{machine_id}/reset", response_model=SimulatorStatusOut, dependencies=CONTROL
)
async def reset_machine(machine_id: MachineTag, runtime: RuntimeDep) -> SimulatorStatusOut:
    """Clear any scenario and restore the machine's initial condition."""
    return await _send(runtime, ResetCommand(machine_id=machine_id.upper()))

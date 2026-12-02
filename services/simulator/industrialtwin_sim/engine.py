"""Simulation engine: owns the machine models, applies commands, produces telemetry.

Pure logic with no I/O, so it is unit-testable without a broker.
"""

import random
import uuid
from datetime import UTC, datetime

from industrialtwin_common.messages import (
    CommandResult,
    ConfigureCommand,
    MachineSimStatus,
    ResetCommand,
    ScenarioCommand,
    SimulationTruth,
    SimulatorCommand,
    SimulatorStatus,
    StartCommand,
    StopCommand,
    TelemetryMessage,
)
from industrialtwin_common.physics import MachineModel

from industrialtwin_sim.fleet import Fleet


class CommandError(ValueError):
    pass


class Simulator:
    def __init__(
        self,
        fleet: Fleet,
        *,
        publish_interval_s: float = 1.0,
        time_scale: float = 1.0,
        seed: int | None = None,
    ) -> None:
        self.factory_id = fleet.factory_id
        self.publish_interval_s = publish_interval_s
        self.time_scale = time_scale
        self.running = False
        self.started_at: datetime | None = None
        self.messages_published = 0
        self.last_command: CommandResult | None = None
        master = random.Random(seed)
        self.machines: dict[str, MachineModel] = {
            spec.machine_id: MachineModel(spec, random.Random(master.getrandbits(64)))
            for spec in fleet.machines
        }

    # --- commands -------------------------------------------------------------------------

    def apply(self, command: SimulatorCommand) -> CommandResult:
        try:
            self._apply(command)
            result = CommandResult(command_id=command.command_id, ok=True)
        except CommandError as exc:
            result = CommandResult(command_id=command.command_id, ok=False, error=str(exc))
        self.last_command = result
        return result

    def _machine(self, machine_id: str) -> MachineModel:
        try:
            return self.machines[machine_id]
        except KeyError:
            raise CommandError(f"unknown machine {machine_id!r}") from None

    def _apply(self, command: SimulatorCommand) -> None:
        match command:
            case StartCommand():
                if not self.running:
                    self.running = True
                    self.started_at = datetime.now(UTC)
            case StopCommand():
                self.running = False
            case ConfigureCommand():
                if command.enabled_machines is not None:
                    unknown = set(command.enabled_machines) - self.machines.keys()
                    if unknown:
                        raise CommandError(f"unknown machines: {', '.join(sorted(unknown))}")
                    for machine_id, model in self.machines.items():
                        model.enabled = machine_id in command.enabled_machines
                if command.publish_interval_s is not None:
                    self.publish_interval_s = command.publish_interval_s
                if command.time_scale is not None:
                    self.time_scale = command.time_scale
            case ScenarioCommand():
                self._machine(command.machine_id).inject(command.scenario, command.intensity)
            case ResetCommand():
                self._machine(command.machine_id).reset()

    # --- simulation -----------------------------------------------------------------------

    def tick(self, now: datetime | None = None) -> list[TelemetryMessage]:
        """Advance one publish interval (scaled) and return the messages to publish."""
        if not self.running:
            return []
        now = now or datetime.now(UTC)
        dt = self.publish_interval_s * self.time_scale
        messages: list[TelemetryMessage] = []
        for machine_id, model in self.machines.items():
            if not model.enabled:
                continue
            metrics = model.step(dt)
            if metrics is None:  # communication failure: the machine goes silent
                continue
            messages.append(
                TelemetryMessage(
                    message_id=uuid.uuid4(),
                    factory_id=self.factory_id,
                    machine_id=machine_id,
                    timestamp=now,
                    seq=model.seq,
                    metrics=metrics,
                    sim=SimulationTruth(
                        scenario=model.scenario.scenario if model.scenario else None,
                        health=round(model.health, 4),
                    ),
                )
            )
        return messages

    def status(self, *, online: bool = True) -> SimulatorStatus:
        return SimulatorStatus(
            online=online,
            factory_id=self.factory_id,
            running=self.running,
            publish_interval_s=self.publish_interval_s,
            time_scale=self.time_scale,
            messages_published=self.messages_published,
            started_at=self.started_at,
            updated_at=datetime.now(UTC),
            machines=[
                MachineSimStatus(
                    machine_id=machine_id,
                    name=model.spec.name,
                    machine_type=model.spec.machine_type,
                    enabled=model.enabled,
                    health=round(model.health, 4),
                    scenario=model.scenario.scenario if model.scenario else None,
                    scenario_progress=round(model.scenario.progress, 3) if model.scenario else 0,
                )
                for machine_id, model in self.machines.items()
            ],
            last_command=self.last_command,
        )

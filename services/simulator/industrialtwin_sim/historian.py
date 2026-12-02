"""Historian: generate past run-to-failure telemetry and publish it through the real pipeline.

A predictive-maintenance model needs history that contains failures. The live simulator
starts from today, so this module replays *synthetic* past "lives" for every machine in the
fleet — healthy runs with transient faults, slow degradations and bearing wear at random
rates, each degradation ending when ground-truth health reaches ``FAILURE_HEALTH`` — then a
maintenance gap, then the next life.

It publishes over MQTT like live telemetry, so the API validates and stores it in PostgreSQL
exactly as it would real readings; the ML pipeline then trains from PostgreSQL. Every message
carries the ground truth (``sim.health``, ``sim.scenario``) used only for labels.

    python -m industrialtwin_sim.historian --lives 6 --seed 42

Deterministic for a given seed and fleet. Synthetic data: suitable for building and testing
the pipeline, not for claiming real-world accuracy.
"""

import argparse
import asyncio
import contextlib
import logging
import math
import random
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from industrialtwin_common.fleet import Fleet, MachineSpec
from industrialtwin_common.messages import (
    FAILURE_HEALTH,
    Scenario,
    SimulationTruth,
    TelemetryMessage,
)
from industrialtwin_common.mqtt import MqttService, MqttSettings
from industrialtwin_common.physics import MachineModel
from industrialtwin_common.topics import telemetry_topic

from industrialtwin_sim.config import SimSettings
from industrialtwin_sim.fleet import load_fleet

logger = logging.getLogger("industrialtwin_sim.historian")

HOUR = 3_600.0
TRANSIENTS = (
    Scenario.OVERHEATING,
    Scenario.PRESSURE_DROP,
    Scenario.POWER_SURGE,
    Scenario.SENSOR_DISCONNECT,
    Scenario.COMM_FAILURE,
)


@dataclass(frozen=True)
class Transient:
    start_s: float
    duration_s: float
    scenario: Scenario


@dataclass(frozen=True)
class LifePlan:
    """One machine life: from commissioning/repair until failure or the observation cap."""

    kind: str  # "degradation" | "bearing_wear" | "healthy"
    initial_health: float
    onset_s: float  # when degradation starts (ignored for healthy lives)
    intensity: float
    max_duration_s: float
    transients: tuple[Transient, ...] = ()


@dataclass
class LifeRecord:
    plan: LifePlan
    steps: int = 0
    failed: bool = False
    gap_after_s: float = 0.0
    points: list[tuple[float, dict[str, float | None] | None, Scenario | None, float]] = field(
        default_factory=list
    )


def plan_lives(rng: random.Random, n: int, max_hours: float) -> list[LifePlan]:
    plans: list[LifePlan] = []
    for _ in range(n):
        r = rng.random()
        kind = "degradation" if r < 0.45 else "bearing_wear" if r < 0.65 else "healthy"
        # Log-uniform rate: failures between a few hours and a few days after onset.
        intensity = math.exp(rng.uniform(math.log(0.02), math.log(0.5)))
        transients: list[Transient] = []
        if kind == "healthy":
            for _ in range(rng.randint(0, 3)):
                scenario = rng.choice(TRANSIENTS)
                # Communication outages stay short so they read as gaps, not maintenance.
                dur = (
                    rng.uniform(5, 20) if scenario is Scenario.COMM_FAILURE else rng.uniform(20, 90)
                )
                transients.append(
                    Transient(rng.uniform(1, max_hours - 2) * HOUR, dur * 60, scenario)
                )
        plans.append(
            LifePlan(
                kind=kind,
                initial_health=rng.uniform(0.85, 1.0),
                onset_s=rng.uniform(2, 24) * HOUR,
                intensity=intensity,
                max_duration_s=max_hours * HOUR,
                transients=tuple(sorted(transients, key=lambda t: t.start_s)),
            )
        )
    return plans


def simulate_life(
    spec: MachineSpec, plan: LifePlan, rng: random.Random, step_s: float, keep: bool
) -> LifeRecord:
    """Run one life. With ``keep``, record every reading (relative time, metrics, truth)."""
    model = MachineModel(spec, rng)
    model.health = plan.initial_health
    record = LifeRecord(plan)
    t = 0.0
    active: Transient | None = None
    degradation_scenario = (
        Scenario.DEGRADATION if plan.kind == "degradation" else Scenario.BEARING_WEAR
    )
    while t < plan.max_duration_s:
        if plan.kind != "healthy" and model.scenario is None and t >= plan.onset_s:
            model.inject(degradation_scenario, plan.intensity)
        if plan.kind == "healthy":
            if active is not None and t >= active.start_s + active.duration_s:
                model.scenario = None  # fault cleared; health is not reset
                active = None
            if active is None:
                for tr in plan.transients:
                    if tr.start_s <= t < tr.start_s + tr.duration_s:
                        model.inject(tr.scenario, 1.0)
                        active = tr
                        break
        metrics = model.step(step_s)
        t += step_s
        record.steps += 1
        if keep:
            scenario = model.scenario.scenario if model.scenario else None
            values = metrics.model_dump() if metrics is not None else None
            record.points.append((t, values, scenario, round(model.health, 4)))
        if model.health <= FAILURE_HEALTH:
            record.failed = True
            break
    return record


@dataclass(frozen=True)
class HistoryConfig:
    lives_per_machine: int = 6
    max_life_hours: float = 60.0
    step_s: float = 60.0
    seed: int = 42


def generate_history(
    fleet: Fleet, end: datetime, config: HistoryConfig = HistoryConfig()
) -> Iterator[TelemetryMessage]:
    """Yield telemetry for every machine's past lives, ending before ``end``. Deterministic."""
    for index, spec in enumerate(fleet.machines):
        seed = config.seed * 1_000 + index
        plans = plan_lives(random.Random(seed), config.lives_per_machine, config.max_life_hours)
        gaps = random.Random(seed + 1)

        # Pass 1: how long is each life? (needed to anchor the timeline at ``end``)
        sim_rng = random.Random(seed + 2)
        durations = [
            simulate_life(spec, p, sim_rng, config.step_s, keep=False).steps * config.step_s
            for p in plans
        ]
        gap_s = [gaps.uniform(1, 3) * HOUR for _ in plans]  # maintenance after each life
        start = end - timedelta(seconds=sum(durations) + sum(gap_s))

        # Pass 2: same RNG stream -> identical lives, now emitted with timestamps.
        sim_rng = random.Random(seed + 2)
        cursor = start
        seq = 0
        for plan, gap in zip(plans, gap_s, strict=True):
            life = simulate_life(spec, plan, sim_rng, config.step_s, keep=True)
            for t_rel, values, scenario, health in life.points:
                seq += 1
                if values is None:  # communication failure: nothing was sent
                    continue
                yield TelemetryMessage(
                    message_id=uuid.uuid4(),
                    factory_id=fleet.factory_id,
                    machine_id=spec.machine_id,
                    timestamp=cursor + timedelta(seconds=t_rel),
                    seq=seq,
                    metrics=values,
                    sim=SimulationTruth(scenario=scenario, health=health),
                )
            cursor += timedelta(seconds=life.steps * config.step_s + gap)


async def publish_history(
    settings: SimSettings, config: HistoryConfig, end: datetime, rate: float
) -> int:
    fleet = load_fleet(settings.fleet_file)
    mqtt = MqttService(
        MqttSettings(
            host=settings.mqtt_host,
            port=settings.mqtt_port,
            client_id=f"{settings.client_id}-historian",
            username=settings.mqtt_username,
            password=settings.mqtt_password,
        )
    )
    task = asyncio.create_task(mqtt.run())
    sent = 0
    try:
        if not await mqtt.wait_connected(15):
            raise SystemExit(
                f"cannot reach MQTT broker at {settings.mqtt_host}:{settings.mqtt_port}"
            )
        started = time.monotonic()
        for message in generate_history(fleet, end, config):
            await mqtt.publish(
                telemetry_topic(message.factory_id, message.machine_id), message.to_json(), qos=1
            )
            sent += 1
            # Pace publishing so the API's ingest queue is never overrun.
            ahead = sent / rate - (time.monotonic() - started)
            if ahead > 0:
                await asyncio.sleep(ahead)
            if sent % 20_000 == 0:
                logger.info("published %d historical readings", sent)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    return sent


def main() -> None:
    parser = argparse.ArgumentParser(description="Publish synthetic run-to-failure history.")
    parser.add_argument("--lives", type=int, default=6, help="Lives per machine")
    parser.add_argument("--max-life-hours", type=float, default=60.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--step-s",
        type=float,
        default=60.0,
        help="Simulated seconds between readings. 60 = one reading per minute (the history "
        "the current models were trained on); e.g. 1 matches live machines and gives the "
        "within-minute statistics (min/max/std/rate of change) real values",
    )
    parser.add_argument(
        "--end-hours-ago", type=float, default=2.0, help="History ends this long before now"
    )
    parser.add_argument("--rate", type=float, default=2_000, help="Messages per second")
    args = parser.parse_args()

    settings = SimSettings()
    logging.basicConfig(
        level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(message)s"
    )
    logging.getLogger("aiomqtt").setLevel(logging.WARNING)
    if not 0 < args.step_s <= 60:
        parser.error("--step-s must be in (0, 60]")
    config = HistoryConfig(
        lives_per_machine=args.lives,
        max_life_hours=args.max_life_hours,
        step_s=args.step_s,
        seed=args.seed,
    )
    end = datetime.now(UTC) - timedelta(hours=args.end_hours_ago)
    sent = asyncio.run(publish_history(settings, config, end, args.rate))
    logger.info("done: %d historical readings published (ending %s)", sent, end.isoformat())


if __name__ == "__main__":
    main()

import itertools
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from industrialtwin_common.messages import FAILURE_HEALTH, Scenario, TelemetryMessage

from industrialtwin_sim.fleet import load_fleet
from industrialtwin_sim.historian import HistoryConfig, generate_history, plan_lives

END = datetime(2026, 6, 1, tzinfo=UTC)
DEGRADING = {Scenario.DEGRADATION, Scenario.BEARING_WEAR}
SMALL = HistoryConfig(lives_per_machine=4, max_life_hours=30, step_s=300, seed=7)


def _history(config: HistoryConfig = SMALL) -> list[TelemetryMessage]:
    fleet = load_fleet()
    fleet = fleet.model_copy(update={"machines": fleet.machines[:3]})
    return list(generate_history(fleet, END, config))


def test_deterministic_for_a_seed() -> None:
    a, b = _history(), _history()

    def key(m: TelemetryMessage) -> tuple[object, ...]:
        return (m.machine_id, m.timestamp, m.metrics, m.sim)

    assert [key(m) for m in a] == [key(m) for m in b]
    other = _history(HistoryConfig(lives_per_machine=4, max_life_hours=30, step_s=300, seed=8))
    assert [key(m) for m in a] != [key(m) for m in other]


def test_timeline_is_ordered_in_the_past_with_ground_truth() -> None:
    by_machine: dict[str, list[TelemetryMessage]] = defaultdict(list)
    for m in _history():
        by_machine[m.machine_id].append(m)
        assert m.sim is not None
        assert m.timestamp < END
    for msgs in by_machine.values():
        times = [m.timestamp for m in msgs]
        assert times == sorted(times) and len(set(times)) == len(times)


def test_degrading_lives_end_at_failure_then_a_maintenance_gap() -> None:
    by_machine: dict[str, list[TelemetryMessage]] = defaultdict(list)
    for m in _history(HistoryConfig(lives_per_machine=6, max_life_hours=60, step_s=300, seed=3)):
        by_machine[m.machine_id].append(m)

    failures = 0
    for msgs in by_machine.values():
        for prev, cur in itertools.pairwise(msgs):
            gap = cur.timestamp - prev.timestamp
            assert prev.sim is not None and cur.sim is not None
            if gap >= timedelta(hours=1):  # a new life began (maintenance gap)
                if prev.sim.health <= FAILURE_HEALTH:
                    failures += 1
                # After maintenance the machine starts healthy again.
                assert cur.sim.health >= 0.8
    assert failures > 0, "expected at least one run-to-failure life"


def test_health_never_rises_within_a_degrading_life() -> None:
    msgs = [m for m in _history() if m.machine_id == "PMP-101"]
    # Split into lives at maintenance gaps, then check each degrading life on its own.
    lives: list[list[TelemetryMessage]] = [[]]
    for prev, cur in itertools.pairwise(msgs):
        lives[-1].append(prev)
        if cur.timestamp - prev.timestamp >= timedelta(hours=1):
            lives.append([])
    lives[-1].append(msgs[-1])
    checked = 0
    for life in lives:
        healths = [m.sim.health for m in life if m.sim and m.sim.scenario is not None]
        if any(m.sim and m.sim.scenario in DEGRADING for m in life):
            checked += 1
            assert all(b <= a + 1e-9 for a, b in itertools.pairwise(healths))
    assert checked > 0


def test_plan_mix_and_ranges() -> None:
    import random

    plans = plan_lives(random.Random(1), 400, 60)
    kinds = {p.kind for p in plans}
    assert kinds == {"degradation", "bearing_wear", "healthy"}
    assert all(0.85 <= p.initial_health <= 1.0 for p in plans)
    assert all(0.02 <= p.intensity <= 0.5 for p in plans)
    assert any(p.transients for p in plans if p.kind == "healthy")

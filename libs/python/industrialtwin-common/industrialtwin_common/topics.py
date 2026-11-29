"""MQTT topic scheme.

    industrialtwin/{factory_id}/{machine_id}/telemetry   device -> platform (QoS 1)
    industrialtwin/{factory_id}/simulator/command        platform -> simulator (QoS 1)
    industrialtwin/{factory_id}/simulator/status         simulator -> platform (QoS 1, retained)

``simulator`` is therefore a reserved machine id.
"""

import re
from dataclasses import dataclass

ROOT = "industrialtwin"
SIMULATOR_SEGMENT = "simulator"

TELEMETRY_SUBSCRIPTION = f"{ROOT}/+/+/telemetry"
SIMULATOR_STATUS_SUBSCRIPTION = f"{ROOT}/+/{SIMULATOR_SEGMENT}/status"

# Same shape as API tags: upper-case letters, digits, '_' and '-'. Excludes MQTT
# wildcards and separators ('+', '#', '/') by construction.
_ID = re.compile(r"^[A-Z0-9][A-Z0-9_-]{0,31}$")


class TopicError(ValueError):
    pass


def validate_id(value: str, kind: str) -> str:
    if not _ID.fullmatch(value):
        raise TopicError(f"invalid {kind}: {value!r}")
    return value


def telemetry_topic(factory_id: str, machine_id: str) -> str:
    validate_id(factory_id, "factory_id")
    validate_id(machine_id, "machine_id")
    if machine_id == SIMULATOR_SEGMENT.upper():
        raise TopicError("machine_id 'SIMULATOR' is reserved")
    return f"{ROOT}/{factory_id}/{machine_id}/telemetry"


def simulator_command_topic(factory_id: str) -> str:
    return f"{ROOT}/{validate_id(factory_id, 'factory_id')}/{SIMULATOR_SEGMENT}/command"


def simulator_status_topic(factory_id: str) -> str:
    return f"{ROOT}/{validate_id(factory_id, 'factory_id')}/{SIMULATOR_SEGMENT}/status"


@dataclass(frozen=True)
class TelemetryTopic:
    factory_id: str
    machine_id: str


def parse_telemetry_topic(topic: str) -> TelemetryTopic:
    parts = topic.split("/")
    if len(parts) != 4 or parts[0] != ROOT or parts[3] != "telemetry":
        raise TopicError(f"not a telemetry topic: {topic!r}")
    return TelemetryTopic(
        factory_id=validate_id(parts[1], "factory_id"),
        machine_id=validate_id(parts[2], "machine_id"),
    )


def parse_simulator_status_topic(topic: str) -> str:
    """Return the factory id of a simulator status topic."""
    parts = topic.split("/")
    if len(parts) != 4 or parts[0] != ROOT or parts[2:] != [SIMULATOR_SEGMENT, "status"]:
        raise TopicError(f"not a simulator status topic: {topic!r}")
    return validate_id(parts[1], "factory_id")

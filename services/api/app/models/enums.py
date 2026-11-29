"""Domain enumerations.

Stored as VARCHAR + CHECK constraint (not native PG enums) so adding a value
is a simple constraint change in a migration.
"""

from enum import StrEnum


class AssetType(StrEnum):
    PUMP = "pump"
    MOTOR = "motor"
    COMPRESSOR = "compressor"
    FAN = "fan"
    GEARBOX = "gearbox"


class AssetStatus(StrEnum):
    OPERATIONAL = "operational"
    MAINTENANCE = "maintenance"
    OFFLINE = "offline"
    DECOMMISSIONED = "decommissioned"


class SensorType(StrEnum):
    VIBRATION = "vibration"
    TEMPERATURE = "temperature"
    CURRENT = "current"
    PRESSURE = "pressure"
    FLOW = "flow"
    SPEED = "speed"
    POWER = "power"
    UTILIZATION = "utilization"


class MachineState(StrEnum):
    """Operational state derived from telemetry against the machine's limits.

    Ordered by severity, except OFFLINE which means "no data", not "worse than critical".
    """

    NORMAL = "normal"
    DEGRADED = "degraded"  # approaching a warning limit
    WARNING = "warning"  # past a warning limit, or a sensor stopped reporting
    CRITICAL = "critical"  # past an alarm limit
    OFFLINE = "offline"  # no telemetry recently


# Telemetry metric field -> the sensor type whose limits apply to it.
METRIC_SENSOR_TYPES: dict[str, SensorType] = {
    "temperature_c": SensorType.TEMPERATURE,
    "vibration_mm_s": SensorType.VIBRATION,
    "pressure_bar": SensorType.PRESSURE,
    "current_a": SensorType.CURRENT,
    "power_kw": SensorType.POWER,
    "rpm": SensorType.SPEED,
    "utilization_pct": SensorType.UTILIZATION,
}

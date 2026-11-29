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

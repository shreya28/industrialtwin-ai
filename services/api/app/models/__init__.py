"""ORM models. Every model module is imported here so ``Base.metadata`` registers it for Alembic."""

from app.models.asset import Asset
from app.models.enums import (
    METRIC_SENSOR_TYPES,
    AssetStatus,
    AssetType,
    MachineState,
    SensorType,
)
from app.models.intelligence import DriftEvent, MachineAnomaly
from app.models.prediction import MachinePrediction
from app.models.reading import SensorReading
from app.models.sensor import Sensor
from app.models.simulation import SimulationRun
from app.models.site import Site
from app.models.telemetry import MachineReading, MachineStateRecord

__all__ = [
    "METRIC_SENSOR_TYPES",
    "Asset",
    "AssetStatus",
    "AssetType",
    "DriftEvent",
    "MachineAnomaly",
    "MachinePrediction",
    "MachineReading",
    "MachineState",
    "MachineStateRecord",
    "Sensor",
    "SensorReading",
    "SensorType",
    "SimulationRun",
    "Site",
]

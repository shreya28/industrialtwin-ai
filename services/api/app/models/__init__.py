"""ORM models. Every model module is imported here so ``Base.metadata`` registers it for Alembic."""

from app.models.analytics import (
    AnalyticsJob,
    MachineRollup,
    Recommendation,
    RecommendationStatus,
)
from app.models.asset import Asset
from app.models.copilot import (
    AnswerMode,
    CopilotConversation,
    CopilotMessage,
    CopilotRole,
    CopilotUsage,
)
from app.models.enums import (
    METRIC_SENSOR_TYPES,
    AssetStatus,
    AssetType,
    MachineState,
    SensorType,
)
from app.models.integrations import (
    ApiKey,
    ApiRequest,
    EnvironmentReading,
    Integration,
    IntegrationEvent,
    IntegrationKind,
    IntegrationStatus,
    WebhookDelivery,
    WebhookDeliveryStatus,
    WebhookEndpoint,
)
from app.models.intelligence import DriftEvent, MachineAnomaly
from app.models.operations import (
    Alert,
    AlertRule,
    AlertSeverity,
    AlertStatus,
    AuditLog,
    Incident,
    IncidentEvent,
    IncidentStatus,
    Notification,
    User,
    UserRole,
    WorkOrder,
    WorkOrderEvent,
    WorkOrderPriority,
    WorkOrderStatus,
)
from app.models.org import AuthSession, Invitation, Organization, SiteMembership
from app.models.prediction import MachinePrediction
from app.models.push import PushDevice
from app.models.reading import SensorReading
from app.models.sensor import Sensor
from app.models.simulation import SimulationRun
from app.models.site import Site
from app.models.telemetry import MachineReading, MachineStateRecord

__all__ = [
    "METRIC_SENSOR_TYPES",
    "Alert",
    "AlertRule",
    "AlertSeverity",
    "AlertStatus",
    "AnalyticsJob",
    "AnswerMode",
    "ApiKey",
    "ApiRequest",
    "Asset",
    "AssetStatus",
    "AssetType",
    "AuditLog",
    "AuthSession",
    "CopilotConversation",
    "CopilotMessage",
    "CopilotRole",
    "CopilotUsage",
    "DriftEvent",
    "EnvironmentReading",
    "Incident",
    "IncidentEvent",
    "IncidentStatus",
    "Integration",
    "IntegrationEvent",
    "IntegrationKind",
    "IntegrationStatus",
    "Invitation",
    "MachineAnomaly",
    "MachinePrediction",
    "MachineReading",
    "MachineRollup",
    "MachineState",
    "MachineStateRecord",
    "Notification",
    "Organization",
    "PushDevice",
    "Recommendation",
    "RecommendationStatus",
    "Sensor",
    "SensorReading",
    "SensorType",
    "SimulationRun",
    "Site",
    "SiteMembership",
    "User",
    "UserRole",
    "WebhookDelivery",
    "WebhookDeliveryStatus",
    "WebhookEndpoint",
    "WorkOrder",
    "WorkOrderEvent",
    "WorkOrderPriority",
    "WorkOrderStatus",
]

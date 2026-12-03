"""Push device registration (milestone 13)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class PushDeviceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=10, max_length=255, description="Expo push token")
    platform: Literal["ios", "android"]
    app_version: str | None = Field(default=None, max_length=32)


class PushDeviceToken(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=10, max_length=255)


class PushDeviceOut(BaseModel):
    id: uuid.UUID
    platform: str
    app_version: str | None
    token_hint: str = Field(description="Last characters of the token, to tell devices apart")
    created_at: datetime
    last_seen_at: datetime
    active: bool


class PushRegistration(BaseModel):
    device: PushDeviceOut
    push_enabled: bool = Field(
        description="Whether this server sends push notifications (NOTIFICATION_CHANNELS)"
    )

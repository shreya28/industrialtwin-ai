"""Mobile devices registered for push notifications (milestone 13)."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import UUIDPrimaryKey


class PushDevice(UUIDPrimaryKey, Base):
    """One app installation's push token, owned by the user signed in on it.

    A token identifies a device, so it is personal data: it is never returned in full,
    never logged, and deleted when the user signs out on that device. A token re-registered
    by another user moves to that user (the device changed hands or accounts).
    """

    __tablename__ = "push_devices"
    __table_args__ = (Index("ix_push_devices_user_id", "user_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(16))  # "expo"
    token: Mapped[str] = mapped_column(String(255), unique=True)
    platform: Mapped[str] = mapped_column(String(16))  # "ios" | "android"
    app_version: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Set when the provider says the token is no longer valid; such devices are skipped.
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(64))

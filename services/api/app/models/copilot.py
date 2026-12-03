"""Milestone 10 storage: copilot conversations, their messages, and the usage log.

Conversations belong to one user and are only ever returned to that user. Each assistant
message keeps the evidence it was built from (tool calls, source records, sites touched), so
an answer can be audited later, and messages built from a site the user can no longer reach
are withheld when the history is read again.

``copilot_usage`` has one row per model or fallback answer: tokens, latency, estimated cost
and errors. It is also what the per-user rate limits count, so limits hold across API
processes.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, Text, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import Timestamps, UUIDPrimaryKey, str_enum


class CopilotRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class AnswerMode(StrEnum):
    MODEL = "model"  # the language model chose tools and wrote the answer
    GROUNDED = "grounded"  # fallback: tools chosen by rules, answer rendered from their data
    ERROR = "error"  # nothing could be answered


class CopilotConversation(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "copilot_conversations"
    __table_args__ = (Index("ix_copilot_conversations_user_updated", "user_id", "updated_at"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200))
    # What the conversation was opened about: {"machine_id"|"site_id"|"incident_id"|... : id}
    context: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class CopilotMessage(UUIDPrimaryKey, Base):
    __tablename__ = "copilot_messages"
    __table_args__ = (Index("ix_copilot_messages_conversation", "conversation_id", "created_at"),)

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("copilot_conversations.id", ondelete="CASCADE")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    role: Mapped[CopilotRole] = mapped_column(str_enum(CopilotRole, "copilot_role"))
    content: Mapped[str] = mapped_column(Text)
    mode: Mapped[AnswerMode | None] = mapped_column(str_enum(AnswerMode, "copilot_answer_mode"))
    # Records the answer used: [{"type", "id", "label", "link", "at"}]
    sources: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    # Tools called: [{"name", "input", "ok", "error", "duration_ms", "records"}]
    tool_calls: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    chart: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Suggested actions the user may confirm (e.g. a work-order draft); never executed here.
    actions: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    warnings: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    # Sites whose data the answer contains (string ids), for re-checking access on read.
    site_ids: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    model: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str | None] = mapped_column(String(300))


class CopilotUsage(UUIDPrimaryKey, Base):
    __tablename__ = "copilot_usage"
    __table_args__ = (
        Index("ix_copilot_usage_user_created", "user_id", "created_at"),
        Index("ix_copilot_usage_org_created", "organization_id", "created_at"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("copilot_conversations.id", ondelete="SET NULL")
    )
    kind: Mapped[str] = mapped_column(String(24))  # chat | diagnosis | title
    provider: Mapped[str] = mapped_column(String(24))
    model: Mapped[str | None] = mapped_column(String(64))
    mode: Mapped[AnswerMode] = mapped_column(str_enum(AnswerMode, "copilot_usage_mode"))
    error_kind: Mapped[str | None] = mapped_column(String(32))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    llm_calls: Mapped[int] = mapped_column(Integer, default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)

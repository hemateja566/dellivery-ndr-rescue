"""Database models (SQLAlchemy 2.0).

Each table maps to a core concept in the NDR rescue workflow. We enforce
deduplication at the database level (unique constraints) rather than only in
Python, because the database is the source of truth for idempotency.

Table responsibilities:
  shipments            — one row per AWB (the shipment being rescued)
  conversations        — one chat thread per shipment
  messages             — every customer/agent/operator message (masked text)
  shipment_events      — append-only audit timeline (never overwritten)
  tms_actions          — write-ahead ledger of every TMS mutation (idempotent)
  brand_configs        — per-brand tone, allowed actions, reminder policy
"""
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    String, Text, DateTime, ForeignKey, Integer, JSON
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

# Single shared declarative base (defined in db.session) so that metadata.create_all
# registers every table. Importing it here avoids having two incompatible Base classes.
from app.db.session import Base  # noqa: E402  (import after sqlalchemy imports is intentional)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Shipment(Base):
    __tablename__ = "shipments"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # AWB is the natural key from the TMS; enforce uniqueness in the DB.
    awb: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    brand_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    ndr_reason: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    tms_status: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    customer_language: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
    # Optimistic concurrency version so two workers don't overwrite each other.
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    # Relationships (read-only convenience, not cascading deletes)
    conversations: Mapped[list["Conversation"]] = relationship(
        back_populates="shipment", lazy="selectin"
    )
    events: Mapped[list["ShipmentEvent"]] = relationship(
        back_populates="shipment", lazy="selectin"
    )
    tms_actions: Mapped[list["TmsAction"]] = relationship(
        back_populates="shipment", lazy="selectin"
    )

    # Indexes are declared on the columns themselves (index=True / unique=True).
    # Kept out of __table_args__ to avoid duplicate index definitions.


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    shipment_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("shipments.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True, default="NEW_NDR")
    language: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    channel: Mapped[str] = mapped_column(String(32), nullable=False, default="whatsapp_style")
    assigned_operator_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True, index=True,
    )
    ai_paused_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    opted_out_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reminder_sent_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reminder_due_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # Action type awaiting explicit customer confirmation (confirmation gate).
    pending_action: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    # Validated payload for the pending action (used at TMS write time).
    pending_payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    # Final outcome action for eval/reporting (reattempt | address_update |
    # prepaid | rto | opt_out | no_reply | close_politely | redirect | no_promise).
    outcome_action: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    shipment: Mapped["Shipment"] = relationship(back_populates="conversations")
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation", lazy="selectin"
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    sender: Mapped[str] = mapped_column(String(16), nullable=False)  # customer | agent | operator | system
    # Store the MASKED text for logging/display. Original (when needed) lives in
    # access-controlled storage, never in logs or LLM prompts.
    text_masked: Mapped[str] = mapped_column(Text, nullable=False)
    detected_language: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    intent: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)

    conversation: Mapped["Conversation"] = relationship(back_populates="messages")


class ShipmentEvent(Base):
    __tablename__ = "shipment_events"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    shipment_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("shipments.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    conversation_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(64), nullable=False)  # customer | agent | operator | system | tms
    # Redacted JSON payload — never store raw PII here.
    payload_redacted: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)

    shipment: Mapped["Shipment"] = relationship(back_populates="events")


class TmsAction(Base):
    __tablename__ = "tms_actions"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    shipment_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("shipments.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    action_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # Stable idempotency key: same logical action → same key → one TMS mutation.
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    request_hash: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    # Redacted request payload sent to the TMS (credentials/PII stripped).
    request_payload_redacted: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True, default="pending")
    # pending | processing | succeeded | failed | unknown
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Reference returned by the TMS on success (e.g. reschedule ID).
    tms_reference: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    response_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    shipment: Mapped["Shipment"] = relationship(back_populates="tms_actions")


class BrandConfig(Base):
    __tablename__ = "brand_configs"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    brand_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    tone: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)  # friendly | formal | ...
    # Actions this brand allows (e.g. ["reschedule","address_update","prepaid","refusal"]).
    allowed_actions: Mapped[Optional[list[str]]] = mapped_column(JSON, nullable=True)
    # Languages this brand supports.
    supported_languages: Mapped[Optional[list[str]]] = mapped_column(JSON, nullable=True)
    reminder_policy: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class ConversationSecret(Base):
    """Which TMS tenant a conversation belongs to. The key is held encrypted."""
    __tablename__ = "conversation_secrets"

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
    )
    tenant: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    key_encrypted: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

"""Repository layer — database access.

Repositories encapsulate SQL queries so the service layer stays free of raw SQL
and easy to unit-test. All mutations happen inside explicit transactions so the
write-ahead action ledger stays deterministic.
"""
import uuid
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any

from sqlalchemy.orm import Session
from sqlalchemy import select, func, update, desc

from app.models import (
    Shipment, Conversation, Message, ShipmentEvent, TmsAction, BrandConfig,
)
from app.schemas import ShipmentCreate, ShipmentUpdate, OutcomeProposal


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Shipments
# ---------------------------------------------------------------------------
def get_shipment_by_awb(db: Session, awb: str) -> Optional[Shipment]:
    return db.execute(select(Shipment).where(Shipment.awb == awb)).scalar_one_or_none()


def upsert_shipment(db: Session, awb: str, defaults: Dict[str, Any]) -> Shipment:
    """Insert or update a shipment from an NDR event.

    Idempotent on `awb` so re-importing the same NDR never creates duplicates.
    """
    shipment = get_shipment_by_awb(db, awb)
    if shipment:
        for key, value in defaults.items():
            setattr(shipment, key, value)
        shipment.version += 1
        db.add(shipment)
        db.flush()
        return shipment
    shipment = Shipment(awb=awb, **defaults)
    db.add(shipment)
    db.flush()
    return shipment


def update_shipment_status(db: Session, shipment_id: uuid.UUID, status: str) -> Optional[Shipment]:
    shipment = db.get(Shipment, shipment_id)
    if not shipment:
        return None
    shipment.tms_status = status
    db.add(shipment)
    db.flush()
    return shipment


def list_shipments(
    db: Session,
    q: Optional[str] = None,
    reason: Optional[str] = None,
    status: Optional[str] = None,
    language: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> List[Shipment]:
    stmt = select(Shipment)
    if q:
        stmt = stmt.where(Shipment.awb.ilike(f"%{q}%"))
    if reason:
        stmt = stmt.where(Shipment.ndr_reason == reason)
    if status:
        stmt = stmt.where(Shipment.tms_status == status)
    if language:
        stmt = stmt.where(Shipment.customer_language == language)
    stmt = stmt.order_by(desc(Shipment.updated_at)).limit(limit).offset(offset)
    return list(db.execute(stmt).scalars().all())


# ---------------------------------------------------------------------------
# Conversations
# ---------------------------------------------------------------------------
def get_conversation(db: Session, conversation_id: uuid.UUID) -> Optional[Conversation]:
    return db.get(Conversation, conversation_id)


def get_conversation_by_shipment(db: Session, shipment_id: uuid.UUID) -> Optional[Conversation]:
    return db.execute(
        select(Conversation).where(Conversation.shipment_id == shipment_id)
        .order_by(Conversation.started_at.desc()).limit(1)
    ).scalar_one_or_none()


def create_conversation(db: Session, shipment_id: uuid.UUID, language: Optional[str] = None) -> Conversation:
    conversation = Conversation(shipment_id=shipment_id, language=language, state="NEW_NDR")
    db.add(conversation)
    db.flush()
    return conversation


def update_conversation_state(
    db: Session, conversation_id: uuid.UUID, state: str, **fields
) -> Optional[Conversation]:
    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        return None
    conversation.state = state
    for key, value in fields.items():
        if hasattr(conversation, key):
            setattr(conversation, key, value)
    db.add(conversation)
    db.flush()
    return conversation


def set_opted_out(db: Session, conversation_id: uuid.UUID) -> Optional[Conversation]:
    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        return None
    conversation.opted_out_at = utc_now()
    conversation.state = "OPTED_OUT"
    db.add(conversation)
    db.flush()
    return conversation


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------
def create_message(
    db: Session,
    conversation_id: uuid.UUID,
    sender: str,
    text_masked: str,
    detected_language: Optional[str] = None,
    intent: Optional[str] = None,
) -> Message:
    message = Message(
        conversation_id=conversation_id,
        sender=sender,
        text_masked=text_masked,
        detected_language=detected_language,
        intent=intent,
    )
    db.add(message)
    db.flush()
    return message


def get_messages(db: Session, conversation_id: uuid.UUID) -> List[Message]:
    return list(
        db.execute(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.asc())
        ).scalars().all()
    )


# ---------------------------------------------------------------------------
# Shipment events (append-only audit timeline)
# ---------------------------------------------------------------------------
def append_event(
    db: Session,
    shipment_id: uuid.UUID,
    event_type: str,
    actor: str,
    conversation_id: Optional[uuid.UUID] = None,
    payload_redacted: Optional[Dict[str, Any]] = None,
) -> ShipmentEvent:
    """Append an immutable audit event. Never overwrite historical events."""
    event = ShipmentEvent(
        shipment_id=shipment_id,
        conversation_id=conversation_id,
        event_type=event_type,
        actor=actor,
        payload_redacted=payload_redacted,
    )
    db.add(event)
    db.flush()
    return event


def get_timeline(db: Session, shipment_id: uuid.UUID) -> List[ShipmentEvent]:
    return list(
        db.execute(
            select(ShipmentEvent)
            .where(ShipmentEvent.shipment_id == shipment_id)
            .order_by(ShipmentEvent.created_at.asc())
        ).scalars().all()
    )


# ---------------------------------------------------------------------------
# TMS actions (write-ahead ledger)
# ---------------------------------------------------------------------------
def get_tms_action_by_key(db: Session, idempotency_key: str) -> Optional[TmsAction]:
    return db.execute(
        select(TmsAction).where(TmsAction.idempotency_key == idempotency_key)
    ).scalar_one_or_none()


def create_tms_action(
    db: Session,
    shipment_id: uuid.UUID,
    action_type: str,
    idempotency_key: str,
    request_hash: Optional[str] = None,
    request_payload_redacted: Optional[Dict[str, Any]] = None,
) -> TmsAction:
    action = TmsAction(
        shipment_id=shipment_id,
        action_type=action_type,
        idempotency_key=idempotency_key,
        status="pending",
        request_hash=request_hash,
        request_payload_redacted=request_payload_redacted,
    )
    db.add(action)
    db.flush()
    return action


def mark_action_processing(db: Session, action_id: uuid.UUID) -> Optional[TmsAction]:
    action = db.get(TmsAction, action_id)
    if not action:
        return None
    action.status = "processing"
    action.attempts += 1
    db.add(action)
    db.flush()
    return action


def mark_action_succeeded(
    db: Session,
    action_id: uuid.UUID,
    tms_reference: Optional[str] = None,
    response_summary: Optional[str] = None,
) -> Optional[TmsAction]:
    action = db.get(TmsAction, action_id)
    if not action:
        return None
    action.status = "succeeded"
    action.tms_reference = tms_reference
    action.response_summary = response_summary
    db.add(action)
    db.flush()
    return action


def mark_action_unknown(db: Session, action_id: uuid.UUID) -> Optional[TmsAction]:
    action = db.get(TmsAction, action_id)
    if not action:
        return None
    action.status = "unknown"
    db.add(action)
    db.flush()
    return action


def list_pending_or_unknown_actions(db: Session) -> List[TmsAction]:
    """Actions that may need reconciliation after a restart or timeout."""
    return list(
        db.execute(
            select(TmsAction).where(TmsAction.status.in_(["pending", "processing", "unknown"]))
        ).scalars().all()
    )


# ---------------------------------------------------------------------------
# Brand config
# ---------------------------------------------------------------------------
def get_brand_config(db: Session, brand_id: str) -> Optional[BrandConfig]:
    return db.execute(
        select(BrandConfig).where(BrandConfig.brand_id == brand_id)
    ).scalar_one_or_none()

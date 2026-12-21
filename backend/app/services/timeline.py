"""Timeline service — append-only audit trail.

Every meaningful event in a shipment's life is recorded once and never
overwritten: NDR imported, conversation started, inbound/outbound messages,
language selected, intent extracted, validation passed/failed, confirmation
requested/received, TMS action pending/succeeded/failed/unknown, reminder sent,
STOP received, human takeover/release, operator action, resolution.

Each event carries: event id, shipment id, UTC timestamp, actor, event type,
conversation id and a redacted payload.
"""
from __future__ import annotations

from typing import Optional, Dict, Any
import uuid

from sqlalchemy.orm import Session

from app.repositories import append_event, get_timeline


def record(
    db: Session,
    *,
    shipment_id: uuid.UUID,
    event_type: str,
    actor: str,
    conversation_id: Optional[uuid.UUID] = None,
    payload_redacted: Optional[Dict[str, Any]] = None,
) -> uuid.UUID:
    """Append an immutable timeline event. Returns the new event id."""
    event = append_event(
        db, shipment_id=shipment_id, event_type=event_type, actor=actor,
        conversation_id=conversation_id, payload_redacted=payload_redacted,
    )
    db.commit()
    return event.id


def list_timeline(db: Session, shipment_id: uuid.UUID):
    """Return all events for a shipment in chronological order."""
    return get_timeline(db, shipment_id)

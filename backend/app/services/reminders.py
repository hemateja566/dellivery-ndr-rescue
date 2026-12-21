"""Reminder service.

At most ONE reminder per conversation, sent after a configured delay. The
scheduled worker queries due reminders after restart so reminders survive
deployments. STOP suppresses all future reminders.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone, timedelta
from typing import Optional, List

from sqlalchemy.orm import Session

from app.repositories import get_conversation, update_conversation_state, append_event
from app.config import settings


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def schedule_reminder(db: Session, conversation_id: uuid.UUID, delay_minutes: Optional[int] = None) -> Optional[str]:
    """Mark a reminder as due after `delay_minutes`. Returns the conversation id."""
    delay = delay_minutes or settings.reminder_delay_minutes
    conversation = get_conversation(db, conversation_id)
    if not conversation:
        return None
    if conversation.opted_out_at:
        # STOP was received — never schedule reminders.
        return None
    conversation.reminder_due_at = utc_now() + timedelta(minutes=delay)
    db.add(conversation)
    db.commit()
    return str(conversation.id)


def due_reminders(db: Session) -> List:
    """Fetch conversations whose reminder is due and hasn't been sent yet."""
    from app.models import Conversation
    now = utc_now()
    return list(
        db.query(Conversation).filter(
            Conversation.reminder_due_at.isnot(None),
            Conversation.reminder_due_at <= now,
            Conversation.reminder_sent_at.is_(None),
            Conversation.opted_out_at.is_(None),
            Conversation.state.in_(("WAITING_CUSTOMER", "COLLECTING_DETAILS")),
        ).all()
    )


def mark_reminder_sent(db: Session, conversation_id: str) -> None:
    conversation = get_conversation(db, conversation_id)
    if not conversation:
        return
    conversation.reminder_sent_at = utc_now()
    conversation.reminder_due_at = None
    db.add(conversation)
    db.commit()
    append_event(
        db, shipment_id=conversation.shipment_id,
        event_type="reminder_sent", actor="system",
        conversation_id=conversation.id,
        payload_redacted={"conversation_id": str(conversation.id)},
    )
    db.commit()

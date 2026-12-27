"""One reminder per conversation; after that it goes to the NDR desk."""
from __future__ import annotations

from datetime import datetime, timezone, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.agents.templates import say
from app.config import settings
from app.models import Conversation
from app.repositories import append_event, create_message, get_messages

OPEN_STATES = ("WAITING_CUSTOMER", "COLLECTING_DETAILS", "AWAITING_CONFIRMATION")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def schedule_reminder(db: Session, conversation_id: uuid.UUID, delay_minutes: Optional[int] = None):
    conversation = db.get(Conversation, conversation_id)
    if not conversation or conversation.opted_out_at or conversation.reminder_sent_at:
        return None
    delay = settings.reminder_delay_minutes if delay_minutes is None else delay_minutes
    conversation.reminder_due_at = utc_now() + timedelta(minutes=delay)
    db.commit()
    return str(conversation.id)


def run_due_reminders(db: Session) -> int:
    """Send due reminders; hand over conversations that stayed silent after one."""
    handled = 0
    due = db.query(Conversation).filter(
        Conversation.reminder_due_at.isnot(None),
        Conversation.reminder_due_at <= utc_now(),
        Conversation.opted_out_at.is_(None),
        Conversation.ai_paused_at.is_(None),
        Conversation.state.in_(OPEN_STATES),
    ).all()
    for c in due:
        if c.reminder_sent_at is None:
            create_message(db, c.id, "agent", say(c.language or "en", "reminder"))
            c.reminder_sent_at = utc_now()
            c.reminder_due_at = utc_now() + timedelta(minutes=settings.reminder_delay_minutes)
            event = "reminder_sent"
        else:
            replied = any(m.sender == "customer" for m in get_messages(db, c.id))
            c.state, c.reminder_due_at = "ESCALATED", None
            c.outcome_action = c.outcome_action or (None if replied else "no_reply")
            event = "handed_to_desk_no_reply"
        append_event(db, shipment_id=c.shipment_id, conversation_id=c.id, event_type=event, actor="system")
        handled += 1
    db.commit()
    return handled

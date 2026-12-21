"""Operator routes (human takeover / release)."""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.repositories import (
    get_conversation, update_conversation_state, create_message,
    get_messages,
)
from app.models import Conversation
from app.services.timeline import record as record_event

router = APIRouter(tags=["operators"])


@router.post("/conversations/{conversation_id}/takeover")
def takeover(
    conversation_id: uuid.UUID,
    operator_id: str,
    db: Session = Depends(get_db),
):
    """Human operator takes control of a conversation (pauses AI atomically)."""
    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="conversation not found")

    from datetime import datetime, timezone
    conversation.assigned_operator_id = uuid.UUID(operator_id) if operator_id else None
    conversation.ai_paused_at = datetime.now(timezone.utc)
    db.add(conversation)
    db.commit()

    record_event(
        db, shipment_id=conversation.shipment_id, conversation_id=conversation.id,
        event_type="human_takeover", actor="operator",
        payload_redacted={"operator_id": operator_id},
    )
    db.commit()

    create_message(
        db, conversation_id, "operator",
        f"A human agent (operator {operator_id}) has taken over this conversation.",
    )
    db.commit()

    return {"status": "taken_over", "operator_id": operator_id}


@router.post("/conversations/{conversation_id}/release")
def release(
    conversation_id: uuid.UUID,
    operator_id: str,
    db: Session = Depends(get_db),
):
    """Release a conversation back to the AI agent."""
    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="conversation not found")

    if str(conversation.assigned_operator_id) != operator_id:
        raise HTTPException(status_code=403, detail="not the assigned operator")

    conversation.ai_paused_at = None
    conversation.assigned_operator_id = None
    db.add(conversation)
    db.commit()

    record_event(
        db, shipment_id=conversation.shipment_id, conversation_id=conversation.id,
        event_type="human_release", actor="operator",
        payload_redacted={"operator_id": operator_id},
    )
    db.commit()

    create_message(
        db, conversation_id, "system",
        "Conversation released back to the AI agent.",
    )
    db.commit()

    return {"status": "released"}


@router.post("/operators/conversations/{conversation_id}/messages")
def operator_message(
    conversation_id: uuid.UUID,
    operator_id: str,
    text: str,
    db: Session = Depends(get_db),
):
    """Operator sends a message (same safety + audit rules as the agent)."""
    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="conversation not found")

    # Operator messages pass the same audit rules; they don't bypass confirmation.
    from app.services.safety import contains_prohibited_promise
    if contains_prohibited_promise(text):
        raise HTTPException(status_code=400, detail="prohibited content in operator message")

    create_message(db, conversation_id, "operator", text)
    db.commit()
    return {"status": "sent"}

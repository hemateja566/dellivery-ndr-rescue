"""Human takeover, release and operator messages."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.models import Conversation
from app.repositories import create_message
from app.services.pii import mask_pii
from app.services.safety import contains_prohibited_promise
from app.services.timeline import record as record_event

router = APIRouter(tags=["operators"])


class Operator(BaseModel):
    operator_id: str = Field(..., min_length=1, max_length=64)


class OperatorMessage(Operator):
    text: str = Field(..., min_length=1, max_length=2000)


def _find(db: Session, conversation_id: uuid.UUID) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="conversation not found")
    return conversation


def _uid(operator_id: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"operator:{operator_id}")


@router.post("/conversations/{conversation_id}/takeover")
def takeover(conversation_id: uuid.UUID, body: Operator, db: Session = Depends(get_db)):
    """Human operator takes control of a conversation (pauses AI atomically)."""
    conversation = _find(db, conversation_id)
    conversation.assigned_operator_id = _uid(body.operator_id)
    conversation.ai_paused_at = datetime.now(timezone.utc)
    conversation.reminder_due_at = None
    db.add(conversation)
    record_event(
        db,
        shipment_id=conversation.shipment_id,
        conversation_id=conversation.id,
        event_type="human_takeover",
        actor="operator",
        payload_redacted={"operator_id": body.operator_id},
    )
    db.commit()
    create_message(
        db,
        conversation_id,
        "operator",
        f"A human agent (operator {body.operator_id}) has taken over this conversation.",
    )
    db.commit()
    return {"status": "taken_over", "operator_id": body.operator_id}


@router.post("/conversations/{conversation_id}/release")
def release(conversation_id: uuid.UUID, body: Operator, db: Session = Depends(get_db)):
    """Release a conversation back to the AI agent."""
    conversation = _find(db, conversation_id)
    if conversation.assigned_operator_id != _uid(body.operator_id):
        raise HTTPException(status_code=403, detail="not the assigned operator")
    conversation.ai_paused_at = None
    conversation.assigned_operator_id = None
    db.add(conversation)
    record_event(
        db,
        shipment_id=conversation.shipment_id,
        conversation_id=conversation.id,
        event_type="human_release",
        actor="operator",
        payload_redacted={"operator_id": body.operator_id},
    )
    db.commit()
    return {"status": "released"}


@router.post("/operators/conversations/{conversation_id}/messages")
def operator_message(conversation_id: uuid.UUID, body: OperatorMessage,
                     db: Session = Depends(get_db)):
    """Operator sends a message (same safety + audit rules as the agent)."""
    conversation = _find(db, conversation_id)
    if conversation.opted_out_at:
        raise HTTPException(status_code=409, detail="customer opted out")
    if conversation.assigned_operator_id != _uid(body.operator_id):
        raise HTTPException(status_code=403, detail="take over the conversation first")
    if contains_prohibited_promise(body.text):
        raise HTTPException(
            status_code=400,
            detail="message promises a refund, discount or free delivery",
        )
    create_message(db, conversation_id, "operator", mask_pii(body.text))
    record_event(
        db,
        shipment_id=conversation.shipment_id,
        conversation_id=conversation.id,
        event_type="operator_message",
        actor="operator",
        payload_redacted={"operator_id": body.operator_id},
    )
    return {"status": "sent"}

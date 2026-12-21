"""Conversation routes (ops console + customer chat simulator use these)."""
from __future__ import annotations

import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_extractor, get_tms_service
from app.repositories import (
    get_conversation, get_conversation_by_shipment, create_conversation,
    create_message, get_messages, upsert_shipment, get_shipment_by_awb,
)
from app.models import Conversation, Shipment
from app.agents.orchestrator import Orchestrator
from app.schemas import (
    ConversationStart, ConversationOut, MessageIn, MessageOut,
)
from app.services.timeline import record as record_event

router = APIRouter(tags=["conversations"])


@router.post("/conversations", response_model=ConversationOut)
def start_conversation(
    request: ConversationStart,
    db: Session = Depends(get_db),
):
    """Start a rescue conversation for an AWB (ops console or simulator)."""
    shipment = get_shipment_by_awb(db, request.awb)
    if not shipment:
        shipment = upsert_shipment(
            db, awb=request.awb,
            defaults={"ndr_reason": "customer_unreachable", "tms_status": "NDR_CREATED"},
        )
        db.commit()

    conversation = get_conversation_by_shipment(db, shipment.id)
    if not conversation:
        conversation = create_conversation(db, shipment.id)
        db.commit()

    # Send the deterministic opening message.
    from app.agents.prompts import opening_message_for_reason
    opening = opening_message_for_reason(shipment.ndr_reason or "other")
    create_message(db, conversation.id, "agent", opening)
    db.commit()

    from app.agents.state_machine import StateMachine, WAITING_CUSTOMER, CONTACT_PENDING
    from app.repositories import update_conversation_state
    sm = StateMachine(conversation.state)
    sm.transition(CONTACT_PENDING, "conversation_started")
    sm.transition(WAITING_CUSTOMER, "opening_message_sent")
    update_conversation_state(db, conversation.id, sm.current_state)
    db.commit()

    record_event(
        db, shipment_id=shipment.id, conversation_id=conversation.id,
        event_type="conversation_started", actor="system",
        payload_redacted={"awb": request.awb},
    )
    db.commit()

    return ConversationOut(
        id=str(conversation.id), shipment_id=str(conversation.shipment_id),
        state=conversation.state, language=conversation.language,
        opted_out_at=conversation.opted_out_at,
        reminder_sent_at=conversation.reminder_sent_at,
        started_at=conversation.started_at, resolved_at=conversation.resolved_at,
    )


@router.post("/conversations/{conversation_id}/messages", response_model=List[MessageOut])
def send_customer_message(
    conversation_id: uuid.UUID,
    request: MessageIn,
    db: Session = Depends(get_db),
    extractor = Depends(get_extractor),
    tms_service = Depends(get_tms_service),
):
    """Customer (or simulator) sends a message; agent replies synchronously."""
    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="conversation not found")

    orchestrator = Orchestrator(db=db, extractor=extractor, tms_service=tms_service)
    replies = orchestrator.handle_inbound_message(conversation_id, request.text)

    # Return the outbound agent messages created during handling.
    outbound = [m for m in get_messages(db, conversation_id) if m.sender == "agent"]
    # Return only the newly created ones (last N).
    return [
        MessageOut(
            id=str(m.id), conversation_id=str(m.conversation_id), sender=m.sender,
            text_masked=m.text_masked, detected_language=m.detected_language,
            intent=m.intent, created_at=m.created_at,
        )
        for m in outbound[-len(replies):] if replies
    ] or outbound[-1:]


@router.get("/conversations/{conversation_id}", response_model=ConversationOut)
def get_conversation_detail(conversation_id: uuid.UUID, db: Session = Depends(get_db)):
    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="conversation not found")
    return ConversationOut(
        id=str(conversation.id), shipment_id=str(conversation.shipment_id),
        state=conversation.state, language=conversation.language,
        opted_out_at=conversation.opted_out_at,
        reminder_sent_at=conversation.reminder_sent_at,
        started_at=conversation.started_at, resolved_at=conversation.resolved_at,
    )


@router.get("/conversations/{conversation_id}/messages", response_model=List[MessageOut])
def list_messages(conversation_id: uuid.UUID, db: Session = Depends(get_db)):
    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="conversation not found")
    messages = get_messages(db, conversation_id)
    return [
        MessageOut(
            id=str(m.id), conversation_id=str(m.conversation_id), sender=m.sender,
            text_masked=m.text_masked, detected_language=m.detected_language,
            intent=m.intent, created_at=m.created_at,
        )
        for m in messages
    ]


@router.post("/conversations/{conversation_id}/confirm")
def confirm_action(
    conversation_id: uuid.UUID,
    confirmed: bool,
    db: Session = Depends(get_db),
    extractor = Depends(get_extractor),
    tms_service = Depends(get_tms_service),
):
    """Customer confirms (yes) or declines (no) a pending action."""
    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="conversation not found")
    orchestrator = Orchestrator(db=db, extractor=extractor, tms_service=tms_service)
    replies = orchestrator.handle_confirmation(conversation_id, confirmed)
    return {"messages": [{"text": r.text} for r in replies], "state": conversation.state}

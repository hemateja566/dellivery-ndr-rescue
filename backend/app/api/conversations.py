"""Conversation routes for the ops console and chat simulator."""
from __future__ import annotations

import uuid
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.config import settings
from app.models import Conversation, Message
from app.repositories import create_message, get_messages
from app.schemas import ConversationOut, ConversationStart, MessageIn, MessageOut
from app.services.intake import start_for_event
from app.services.tenancy import key_for
from app.services.tms_actions import TmsActionService
from app.services.tms_client import TmsError, TmsNdrEvent, build_tms_client

router = APIRouter(tags=["conversations"])


def _find(db: Session, conversation_id: uuid.UUID) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="conversation not found")
    return conversation


def _out(c: Conversation) -> ConversationOut:
    return ConversationOut(
        id=str(c.id), shipment_id=str(c.shipment_id), state=c.state, language=c.language,
        opted_out_at=c.opted_out_at, reminder_sent_at=c.reminder_sent_at,
        started_at=c.started_at, resolved_at=c.resolved_at,
    )


def _message(m: Message) -> MessageOut:
    return MessageOut(
        id=str(m.id), conversation_id=str(m.conversation_id), sender=m.sender,
        text_masked=m.text_masked, detected_language=m.detected_language,
        intent=m.intent, created_at=m.created_at,
    )


@router.post("/conversations", response_model=ConversationOut)
def start_conversation(request: ConversationStart, db: Session = Depends(get_db)):
    """Start a rescue conversation for an AWB (ops console or simulator)."""
    client = build_tms_client()
    try:
        event = client.get_ndr(request.awb)
    except TmsError:
        raise HTTPException(status_code=502, detail="TMS unavailable, retry")
    if event is None:
        if settings.tms_mode == "real":
            raise HTTPException(status_code=404, detail="no NDR for this AWB")
        event = TmsNdrEvent(awb=request.awb, reason="CUSTOMER_NOT_REACHABLE", status="NDR")
    conversation, _ = start_for_event(db, client, event, None)
    return _out(conversation)


@router.post("/conversations/{conversation_id}/messages", response_model=List[MessageOut])
def send_customer_message(conversation_id: uuid.UUID, request: MessageIn,
                          db: Session = Depends(get_db)):
    """Customer (or simulator) sends a message; agent replies synchronously."""
    _find(db, conversation_id)
    before = {m.id for m in get_messages(db, conversation_id)}
    client = build_tms_client(key_for(db, conversation_id))
    Orchestrator(db=db, tms_service=TmsActionService(db, client)).handle_inbound_message(
        conversation_id, request.text)
    db.commit()
    return [_message(m) for m in get_messages(db, conversation_id) if m.id not in before]


@router.get("/conversations/{conversation_id}", response_model=ConversationOut)
def get_conversation_detail(conversation_id: uuid.UUID, db: Session = Depends(get_db)):
    return _out(_find(db, conversation_id))


@router.get("/conversations/{conversation_id}/messages", response_model=List[MessageOut])
def list_messages(conversation_id: uuid.UUID, db: Session = Depends(get_db)):
    _find(db, conversation_id)
    return [_message(m) for m in get_messages(db, conversation_id)]


@router.post("/conversations/{conversation_id}/confirm")
def confirm_action(conversation_id: uuid.UUID, confirmed: bool,
                   db: Session = Depends(get_db)):
    """Customer confirms (yes) or declines (no) a pending action."""
    _find(db, conversation_id)
    result = Orchestrator(db=db, tms_service=TmsActionService(db)).handle_confirmation(
        conversation_id, confirmed)
    return {"messages": [{"text": r.text} for r in result], "state": _find(db, conversation_id).state}

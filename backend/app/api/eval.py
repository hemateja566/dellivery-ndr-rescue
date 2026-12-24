"""Evaluation endpoints (EXACT contract — do not change paths or field names).

POST /api/eval/conversations
  Request:  { "awb": "...", "tms_api_key": "..." }
  Response: { "conversation_id": "...", "messages": [{"text": "opening message"}] }

POST /api/eval/conversations/{id}/messages
  Request:  { "text": "customer message" }
  Response: { "messages": [{"text": "agent reply"}] }

The message endpoint must NOT return until any required TMS write-back /
reconciliation is finished (synchronous for evaluation).

The first endpoint fetches the shipment's NDR from the TMS using the
tms_api_key supplied in THAT request — never a hardcoded tenant key. That key
is scoped to the request/conversation and never logged.
"""
from __future__ import annotations

import logging
import uuid
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_extractor, get_tms_service
from app.config import settings
from app.services.tms_client import build_tms_client, TMSClient, HttpxTMSClient
from app.repositories import (
    get_shipment_by_awb, upsert_shipment, get_conversation_by_shipment,
    create_conversation, create_message,
)
from app.models import Conversation, Shipment
from app.agents.orchestrator import Orchestrator
from app.agents.prompts import opening_message_for_reason
from app.agents.state_machine import StateMachine, WAITING_CUSTOMER, CONTACT_PENDING
from app.schemas import EvalStartRequest, EvalStartResponse, MessageRequest, EvalMessageResponse, MessageItem
from app.services.timeline import record as record_event

logger = logging.getLogger("dellivery.eval")

router = APIRouter(tags=["evaluation"])


def _eval_enabled() -> bool:
    return settings.enable_eval_hooks


def _require_eval():
    if not _eval_enabled():
        raise HTTPException(status_code=404, detail="evaluation hooks are disabled in this environment")


# ---------------------------------------------------------------------------
# Start a conversation for an NDR shipment (evaluator-supplied TMS key)
# ---------------------------------------------------------------------------
@router.post("/conversations", response_model=EvalStartResponse)
def eval_start_conversation(
    request: EvalStartRequest,
    db: Session = Depends(get_db),
):
    _require_eval()

    # The evaluator's TMS key is scoped to this request — never stored, never logged.
    tms_client: TMSClient = build_tms_client()
    # For the real client, we'd inject the per-request key. HttpxTMSClient takes
    # api_key at construction; here we rebuild it with the request key.
    if isinstance(tms_client, HttpxTMSClient):
        tms_client = HttpxTMSClient(settings.tms_base_url, request.tms_api_key.get_secret_value())

    awb = request.awb.strip()

    # 1. Fetch the NDR from the TMS using the request-supplied key.
    shipment_data = None
    try:
        shipment_data = tms_client.get_shipment(awb)
    except Exception as exc:
        logger.warning("TMS get_shipment failed for awb %s: %s", awb, exc)

    ndr_reason = "customer_unreachable"
    customer_language = None
    tms_status = "NDR_CREATED"
    if isinstance(shipment_data, dict):
        ndr_reason = shipment_data.get("ndr_reason") or shipment_data.get("reason") or ndr_reason
        customer_language = shipment_data.get("customer_language") or shipment_data.get("language")
        tms_status = shipment_data.get("tms_status") or shipment_data.get("status") or tms_status

    # 2. Upsert the shipment locally (idempotent on awb).
    shipment = upsert_shipment(
        db,
        awb=awb,
        defaults={
            "ndr_reason": ndr_reason,
            "tms_status": tms_status,
            "customer_language": customer_language,
        },
    )
    db.commit()

    # 3. Create or safely reuse the conversation.
    conversation = get_conversation_by_shipment(db, shipment.id)
    if not conversation:
        conversation = create_conversation(db, shipment.id, language=customer_language)
        db.commit()

    # 4. Deterministic opening message (no LLM needed).
    opening = opening_message_for_reason(ndr_reason)
    create_message(db, conversation.id, "agent", opening)
    db.commit()

    # 5. Advance state: NEW_NDR -> CONTACT_PENDING -> WAITING_CUSTOMER.
    sm = StateMachine(conversation.state)
    sm.transition(CONTACT_PENDING, "conversation_started")
    sm.transition(WAITING_CUSTOMER, "opening_message_sent")
    from app.repositories import update_conversation_state
    update_conversation_state(db, conversation.id, sm.current_state)
    from app.services.timeline import record as record_event
    record_event(
        db, shipment_id=shipment.id, conversation_id=conversation.id,
        event_type="conversation_started", actor="system",
        payload_redacted={"awb": awb, "ndr_reason": ndr_reason},
    )
    db.commit()

    return EvalStartResponse(
        conversation_id=str(conversation.id),
        messages=[MessageItem(text=opening)],
    )


# ---------------------------------------------------------------------------
# Send one customer message (evaluator drives the conversation turn-by-turn)
# ---------------------------------------------------------------------------
@router.post("/conversations/{conversation_id}/messages", response_model=EvalMessageResponse)
def eval_send_message(
    conversation_id: uuid.UUID = Path(..., description="Conversation id returned by start"),
    request: MessageRequest = ...,
    db: Session = Depends(get_db),
    extractor = Depends(get_extractor),
    tms_service = Depends(get_tms_service),
):
    _require_eval()

    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="conversation not found")

    # Run the full orchestrator synchronously: safety → extract → validate →
    # confirm → TMS write-back / reconcile → resolve. The response is only
    # returned once any required TMS action is finished.
    orchestrator = Orchestrator(db=db, extractor=extractor, tms_service=tms_service)
    replies = orchestrator.handle_inbound_message(conversation_id, request.text)

    reply_texts = [r.text for r in replies]
    if not reply_texts:
        reply_texts = ["I'm here. How can I help with your delivery?"]

    return EvalMessageResponse(messages=[MessageItem(text=t) for t in reply_texts])

"""Evaluation endpoints. Paths and field names are fixed by the challenge."""
from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.agents.orchestrator import Orchestrator
from app.config import settings
from app.models import Conversation
from app.schemas import EvalMessageRequest, EvalMessageResponse, EvalStartRequest, EvalStartResponse, MessageItem
from app.services.intake import start_for_event
from app.services.tenancy import key_for
from app.services.tms_actions import TmsActionService
from app.services.tms_client import TmsAuthError, TmsError, TmsNdrEvent, build_tms_client

logger = logging.getLogger("dellivery.eval")

router = APIRouter(tags=["evaluation"])


def _require_eval():
    if not settings.enable_eval_hooks:
        raise HTTPException(status_code=404, detail="evaluation hooks are disabled in this environment")


@router.post("/conversations", response_model=EvalStartResponse)
def eval_start_conversation(request: EvalStartRequest, db: Session = Depends(get_db)):
    """Evaluator starts a conversation by AWB.

    Reads NDR from TMS using the request-supplied key; create or safely reuse
    conversation; exact response envelope.
    """
    _require_eval()
    client = build_tms_client(request.tms_api_key.get_secret_value())
    try:
        event = client.get_ndr(request.awb)
    except TmsAuthError:
        raise HTTPException(status_code=401, detail="TMS rejected the key")
    except TmsError as exc:
        logger.warning("TMS read failed for %s: %s", request.awb, exc)
        raise HTTPException(status_code=502, detail="TMS unavailable, retry")
    if event is None:
        raise HTTPException(status_code=404, detail="no NDR for this AWB")
    conversation, replies = start_for_event(db, client, event, request.tms_api_key.get_secret_value())
    return EvalStartResponse(
        conversation_id=str(conversation.id),
        messages=[MessageItem(text=r.text) for r in replies],
    )


@router.post("/conversations/{conversation_id}/messages", response_model=EvalMessageResponse)
def eval_send_message(conversation_id: uuid.UUID, request: EvalMessageRequest,
                      db: Session = Depends(get_db)):
    """Evaluator sends customer message. Processes safety/state; completes any
    TMS action/reconciliation before returning."""
    _require_eval()
    conversation = db.get(Conversation, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="conversation not found")
    client = build_tms_client(key_for(db, conversation_id))
    orchestrator = Orchestrator(db=db, tms_service=TmsActionService(db, client))
    replies = orchestrator.handle_inbound_message(conversation_id, request.text)
    db.commit()
    return EvalMessageResponse(messages=[MessageItem(text=r.text) for r in replies])

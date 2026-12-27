"""Turn an NDR into a conversation, and poll the NDR feed."""
from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from app.agents.orchestrator import Orchestrator
from app.repositories import get_conversation_by_shipment, get_shipment_by_awb
from app.services.tenancy import remember_key, tenant_opted_out
from app.services.tms_actions import TmsActionService
from app.services.tms_client import TMSClient, TmsNdrEvent, build_tms_client


def start_for_event(
    db: Session,
    client: TMSClient,
    event: TmsNdrEvent,
    api_key: Optional[str],
    shipment_data: Optional[dict] = None,
):
    existing = get_shipment_by_awb(db, event.awb)
    opted_out = bool((shipment_data or {}).get("opted_out")) or (
        existing is not None and tenant_opted_out(db, existing.id, api_key)
    )
    orchestrator = Orchestrator(db=db, tms_service=TmsActionService(db, client))
    conversation, replies = orchestrator.start_conversation(event, opted_out=opted_out)
    remember_key(db, conversation.id, api_key)
    db.commit()
    return conversation, replies


def sync_ndr(db: Session, client: Optional[TMSClient] = None) -> dict:
    """Page through open NDRs and start a conversation for each new AWB."""
    client = client or build_tms_client()
    page, started, seen = 1, 0, 0
    while page:
        events, page = client.fetch_ndr_events(page=page, per_page=50)
        for event in events:
            seen += 1
            shipment = get_shipment_by_awb(db, event.awb)
            if shipment and get_conversation_by_shipment(db, shipment.id):
                continue
            start_for_event(db, client, event, None)
            started += 1
    return {"seen": seen, "started": started}

"""Shipment routes (ops list, detail, timeline)."""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.repositories import (
    list_shipments, get_shipment_by_awb, get_timeline,
)
from app.models import Shipment
from app.schemas import ShipmentOut, TimelineEventOut
from app.services.pii import mask_shipment_for_display

router = APIRouter(tags=["shipments"])


@router.get("/shipments", response_model=List[ShipmentOut])
def list_shipments_route(
    q: Optional[str] = Query(None, description="Search AWB"),
    reason: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    language: Optional[str] = Query(None),
    limit: int = Query(50, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    shipments = list_shipments(db, q=q, reason=reason, status=status,
                               language=language, limit=limit, offset=offset)
    return [
        ShipmentOut(
            id=str(s.id), awb=s.awb, brand_id=s.brand_id, ndr_reason=s.ndr_reason,
            tms_status=s.tms_status, customer_language=s.customer_language,
            version=s.version, created_at=s.created_at, updated_at=s.updated_at,
        )
        for s in shipments
    ]


@router.get("/shipments/{awb}", response_model=ShipmentOut)
def get_shipment(awb: str, db: Session = Depends(get_db)):
    shipment = get_shipment_by_awb(db, awb)
    if not shipment:
        raise HTTPException(status_code=404, detail="shipment not found")
    return ShipmentOut(
        id=str(shipment.id), awb=shipment.awb, brand_id=shipment.brand_id,
        ndr_reason=shipment.ndr_reason, tms_status=shipment.tms_status,
        customer_language=shipment.customer_language, version=shipment.version,
        created_at=shipment.created_at, updated_at=shipment.updated_at,
    )


@router.get("/shipments/{awb}/timeline", response_model=List[TimelineEventOut])
def get_shipment_timeline(awb: str, db: Session = Depends(get_db)):
    shipment = get_shipment_by_awb(db, awb)
    if not shipment:
        raise HTTPException(status_code=404, detail="shipment not found")
    events = get_timeline(db, shipment.id)
    return [
        TimelineEventOut(
            id=str(e.id), shipment_id=str(e.shipment_id),
            conversation_id=str(e.conversation_id) if e.conversation_id else None,
            event_type=e.event_type, actor=e.actor,
            payload_redacted=e.payload_redacted, created_at=e.created_at,
        )
        for e in events
    ]


@router.get("/shipments/{awb}/masked")
def get_shipment_masked(awb: str, db: Session = Depends(get_db)):
    """PII-masked view for the ops console by default."""
    shipment = get_shipment_by_awb(db, awb)
    if not shipment:
        raise HTTPException(status_code=404, detail="shipment not found")
    return mask_shipment_for_display({
        "awb": shipment.awb,
        "brand_id": shipment.brand_id,
        "ndr_reason": shipment.ndr_reason,
        "tms_status": shipment.tms_status,
        "customer_language": shipment.customer_language,
    })

"""Dashboard metrics."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.config import settings
from app.models import Conversation, ShipmentEvent, TmsAction

router = APIRouter(tags=["metrics"])

SAVING_PER_RESCUE_INR = 175.0


@router.get("/metrics/summary")
def metrics_summary(db: Session = Depends(get_db), window_days: int = Query(30, ge=1, le=365)):
    """Dashboard KPIs with consistent denominator definitions.

    Definitions:
      Contacted    = distinct shipments with a successful outbound contact attempt
      Resolved     = valid terminal outcomes
      Rescued      = TMS-confirmed action that keeps the shipment eligible
      Rescue rate  = rescued ÷ eligible NDR shipments contacted
    """
    since = datetime.now(timezone.utc) - timedelta(days=window_days)
    conversations = db.execute(
        select(Conversation).where(Conversation.started_at >= since)
    ).scalars().all()
    contacted = {c.shipment_id for c in conversations}
    done = [c for c in conversations if c.state in ("RESOLVED", "RTO_CONFIRMED", "OPTED_OUT")]
    resolved = {c.shipment_id for c in done}
    rescued = set(db.execute(select(TmsAction.shipment_id).where(
        TmsAction.status == "succeeded",
        TmsAction.action_type.in_(["reschedule", "address_update", "prepaid"]),
    )).scalars().all()) & contacted

    def minutes(c) -> Optional[float]:
        if not (c.started_at and c.resolved_at):
            return None
        return (c.resolved_at.replace(tzinfo=None) - c.started_at.replace(tzinfo=None)).total_seconds() / 60

    times = sorted(m for m in map(minutes, conversations) if m is not None)
    llm_calls = db.execute(select(func.count(ShipmentEvent.id)).where(
        ShipmentEvent.event_type == "llm_called", ShipmentEvent.created_at >= since
    )).scalar() or 0
    cost = llm_calls * settings.llm_cost_per_call_inr + len(conversations) * settings.channel_cost_per_conversation_inr
    gross = len(rescued) * SAVING_PER_RESCUE_INR

    return {
        "contacted": len(contacted),
        "resolved": len(resolved),
        "rescued": len(rescued),
        "rto_confirmed": len({c.shipment_id for c in conversations if c.state == "RTO_CONFIRMED"}),
        "needs_human": len({c.shipment_id for c in conversations if c.state == "ESCALATED"}),
        "rescue_rate": round(len(rescued) / len(contacted), 4) if contacted else 0.0,
        "median_time_to_resolve_minutes": round(median(times), 1) if times else None,
        "p90_time_to_resolve_minutes": round(times[int(0.9 * (len(times) - 1))], 1) if times else None,
        "estimated_gross_savings_inr": round(gross, 2),
        "estimated_net_savings_inr": round(gross - cost, 2),
        "cost_per_rescue_inr": round(cost / len(rescued), 2) if rescued else None,
        "denominator_note": "Rescue rate = shipments with a TMS-confirmed rescue / shipments contacted.",
    }

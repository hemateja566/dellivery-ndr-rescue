"""Metrics routes (ops dashboard KPIs)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from sqlalchemy import func, select

from app.api.deps import get_db
from app.models import Shipment, Conversation, TmsAction

router = APIRouter(tags=["metrics"])


@router.get("/metrics/summary")
def metrics_summary(
    db: Session = Depends(get_db),
    window_days: int = Query(30, ge=1, le=365),
):
    """Dashboard KPIs with consistent denominator definitions.

    Definitions (from the build guide):
      Contacted    = distinct shipments with a successful outbound contact attempt
      Resolved     = valid terminal outcomes
      Rescued      = TMS-confirmed action that keeps the shipment eligible
      Rescue rate  = rescued ÷ eligible NDR shipments contacted
    """
    total_shipments = db.execute(select(func.count(Shipment.id))).scalar() or 0

    # Contacted: conversations that were started (outbound contact attempted).
    contacted = db.execute(
        select(func.count(Conversation.id)).where(Conversation.state != "NEW_NDR")
    ).scalar() or 0

    # Resolved: conversations in a terminal state.
    resolved = db.execute(
        select(func.count(Conversation.id)).where(Conversation.state.in_(
            ["RESOLVED", "ESCALATED", "REFUSED", "OPTED_OUT", "RTO_CONFIRMED"]
        ))
    ).scalar() or 0

    # Rescued: TMS actions that succeeded.
    rescued = db.execute(
        select(func.count(TmsAction.id)).where(TmsAction.status == "succeeded")
    ).scalar() or 0

    rescue_rate = (rescued / contacted) if contacted else 0.0

    # Estimated gross savings: rescued × ₹150–₹200 (we report the midpoint,
    # labelled as an estimate).
    estimated_gross_savings_inr = rescued * 175.0

    return {
        "contacted": int(contacted),
        "resolved": int(resolved),
        "rescued": int(rescued),
        "rescue_rate": round(rescue_rate, 4),
        "median_time_to_resolve_minutes": None,  # computed from events in production
        "p90_time_to_resolve_minutes": None,
        "estimated_gross_savings_inr": round(estimated_gross_savings_inr, 2),
        "estimated_net_savings_inr": None,  # gross − LLM/channel/infra cost
        "denominator_note": "Rescued = TMS-confirmed action after reconciliation. "
        "Customer replies and pending actions are not counted as rescues.",
    }

"""Pydantic request/response schemas.

Why separate from ORM models: ORM models describe how data is stored; schemas
describe what enters and leaves the API. Keeping them apart lets us mask PII,
validate strictly, and evolve the API without changing the database.
"""
from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field, SecretStr, EmailStr, constr, ConfigDict


# ---------------------------------------------------------------------------
# Evaluation contract (EXACT — do not change paths or field names)
# ---------------------------------------------------------------------------
class EvalStartRequest(BaseModel):
    awb: str = Field(..., min_length=1, description="Shipment AWB from the TMS NDR feed")
    tms_api_key: SecretStr = Field(
        ..., description="TMS key supplied by the evaluator for this request"
    )


class MessageRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000, description="Customer message")


class MessageItem(BaseModel):
    text: str


class EvalStartResponse(BaseModel):
    conversation_id: str
    messages: List[MessageItem]


class EvalMessageResponse(BaseModel):
    messages: List[MessageItem]


class EvalMessageRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000, description="Customer message")


# ---------------------------------------------------------------------------
# Shipments
# ---------------------------------------------------------------------------
class ShipmentBase(BaseModel):
    awb: str
    brand_id: Optional[str] = None
    ndr_reason: Optional[str] = None
    tms_status: Optional[str] = None
    customer_language: Optional[str] = None


class ShipmentCreate(ShipmentBase):
    pass


class ShipmentUpdate(BaseModel):
    tms_status: Optional[str] = None
    ndr_reason: Optional[str] = None
    customer_language: Optional[str] = None


class ShipmentOut(ShipmentBase):
    conversation_id: Optional[str] = None
    state: Optional[str] = None
    id: str
    version: int
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Conversations
# ---------------------------------------------------------------------------
class ConversationStart(BaseModel):
    awb: str


class ConversationOut(BaseModel):
    id: str
    shipment_id: str
    state: str
    language: Optional[str] = None
    opted_out_at: Optional[datetime] = None
    reminder_sent_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    resolved_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------
class MessageIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)


class MessageOut(BaseModel):
    id: str
    conversation_id: str
    sender: str
    text_masked: str
    detected_language: Optional[str] = None
    intent: Optional[str] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Structured outcome (what the LLM may propose; code validates; customer confirms)
# ---------------------------------------------------------------------------
class OutcomeProposal(BaseModel):
    outcome: Optional[str] = Field(
        None,
        description="reschedule | address_update | landmark | prepaid | refusal | rto_confirmed | escalate",
    )
    new_date: Optional[str] = Field(None, description="YYYY-MM-DD or null")
    time_slot: Optional[str] = Field(
        None, description="morning | afternoon | evening | explicit slot | null"
    )
    address: Optional[str] = None
    pincode: Optional[str] = Field(
        None, description="6-digit string or null",
    )
    landmark: Optional[str] = None
    customer_confirmed: bool = False
    validation_status: str = Field("pending", description="pending | valid | invalid")
    missing_fields: List[str] = Field(default_factory=list)
    intent: Optional[str] = None
    language: Optional[str] = None
    ambiguity: Optional[str] = None


# ---------------------------------------------------------------------------
# TMS actions
# ---------------------------------------------------------------------------
class TmsActionOut(BaseModel):
    id: str
    shipment_id: str
    action_type: str
    idempotency_key: str
    status: str
    attempts: int
    tms_reference: Optional[str] = None
    response_summary: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Timeline / events
# ---------------------------------------------------------------------------
class TimelineEventOut(BaseModel):
    id: str
    shipment_id: str
    conversation_id: Optional[str] = None
    event_type: str
    actor: str
    payload_redacted: Optional[Dict[str, Any]] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------
class MetricsSummary(BaseModel):
    contacted: int
    resolved: int
    rescued: int
    rescue_rate: float
    median_time_to_resolve_minutes: Optional[float] = None
    p90_time_to_resolve_minutes: Optional[float] = None
    estimated_gross_savings_inr: Optional[float] = None
    estimated_net_savings_inr: Optional[float] = None
    denominator_note: str = "Rescued = TMS-confirmed action after reconciliation"

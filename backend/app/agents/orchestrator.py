"""Conversation orchestrator: the single entry point for processing an inbound
customer message.

Rules read the message, code validates, the customer confirms, the action
ledger deduplicates, the TMS confirms, the timeline records it.

Outcomes: reattempt | address_update | prepaid | rto | opt_out |
no_reply | close_politely | redirect | no_promise
"""
from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from sqlalchemy.orm import Session

from app.agents import llm
from app.agents import nlu
from app.agents.nlu import nlu_classify
from app.agents.state_machine import (
    ACTION_PENDING, AWAITING_CONFIRMATION, COLLECTING_DETAILS, ESCALATED, NEW_NDR,
    OPTED_OUT, RESOLVED, RTO_CONFIRMED, TERMINAL_STATES, WAITING_CUSTOMER,
)
from app.agents.templates import opening, say
from app.config import settings
from app.models import Conversation, Shipment
from app.repositories import (
    create_conversation, create_message, get_brand_config, get_conversation,
    upsert_shipment,
)
from app.services.pii import mask_pii
from app.services.safety import contains_prohibited_promise
from app.services.timeline import record
from app.services.tms_actions import TmsActionService

logger = logging.getLogger("dellivery.orchestrator")

GOLD = {
    "reschedule": "reattempt",
    "address_update": "address_update",
    "prepaid": "prepaid",
    "refusal": "rto",
}

DONE = {
    "reschedule": "done_reschedule",
    "address_update": "done_address",
    "prepaid": "done_prepaid",
    "refusal": "done_rto",
}

LANGUAGES = {
    "en": "en", "english": "en", "hi": "hi", "hindi": "hi", "hinglish": "hinglish",
    "ta": "ta", "tamil": "ta",
}

MAX_UNCLEAR = 3


def re_has_digit(text: str) -> bool:
    return any(c.isdigit() for c in text)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class AgentReply:
    text: str
    state: str
    awaiting_confirmation: bool = False
    terminal: bool = False
    action_succeeded: bool = False
    action_reference: Optional[str] = None
    escalated: bool = False


class Orchestrator:
    def __init__(self, db: Session, tms_service: TmsActionService):
        self.db = db
        self.tms_service = tms_service

    # ── Start ────────────────────────────────────────────────────────────
    def start_conversation(
        self,
        event: TmsNdrEvent,
        *,
        opted_out: bool = False,
    ):
        from app.repositories import create_conversation, get_shipment_by_awb, update_conversation_state

        shipment = upsert_shipment(self.db, event.awb, {
            "ndr_reason": event.reason,
            "brand_id": event.brand,
            "customer_language": LANGUAGES.get((event.customer_language or "").lower()),
            "tms_status": "NDR_OPEN",
        })
        conversation = create_conversation(self.db, shipment.id, language=shipment.customer_language)
        record(
            self.db,
            shipment_id=shipment.id,
            conversation_id=conversation.id,
            event_type="ndr_received",
            actor="tms",
            payload_redacted={"reason": event.reason},
        )
        if opted_out:
            conversation.state = OPTED_OUT
            conversation.opted_out_at = utc_now()
            self.db.commit()
            return conversation, []
        brand = event.brand or "Dellivery"
        text = opening(conversation.language or "en", event.reason, brand)
        config = get_brand_config(self.db, event.brand or "default")
        if config and config.tone == "formal":
            text = text.replace("Hello!", "Dear customer,")
        conversation.state = WAITING_CUSTOMER
        conversation.started_at = utc_now()
        conversation.reminder_due_at = utc_now() + timedelta(minutes=settings.reminder_delay_minutes)
        conversation.pending_payload = {"city": event.city}
        replies = [self._send(conversation, text)]
        record(
            self.db,
            shipment_id=shipment.id,
            conversation_id=conversation.id,
            event_type="conversation_started",
            actor="system",
            payload_redacted={"awb": event.awb},
        )
        return conversation, replies

    # ── Inbound ──────────────────────────────────────────────────────────
    def handle_inbound_message(self, conversation_id: uuid.UUID, text: str) -> List[AgentReply]:
        conversation = get_conversation(self.db, conversation_id)
        if not conversation:
            return []
        shipment = self.db.get(Shipment, conversation.shipment_id)
        self.db.refresh(conversation)

        # Handle pending customer confirmation before calling the LLM
        if conversation.state == AWAITING_CONFIRMATION:
            normalized = text.strip().lower().strip(" \t\r\n.!?,;:'\"")
            yes_words = {"yes", "y", "yeah", "yep", "yes please", "confirm", "confirmed",
                        "okay", "ok", "haan", "sahi"}
            no_words = {"no", "n", "no thanks", "no please", "cancel", "don't"}
            if normalized in yes_words:
                return self.handle_confirmation(conversation_id, confirmed=True)
            if normalized in no_words:
                return self.handle_confirmation(conversation_id, confirmed=False)
            reply = ("Please reply 'yes' to confirm the pending action, "
                     "or 'no' to cancel it.")
            replies = [self._send(conversation, reply)]
            return replies

        # ── Extract intent & fields (LLM proposes) ────────────────────────
        extraction = llm.classify(text) if settings.gemini_api_key else None
        intent = nlu_classify(text) if not extraction else None

        if not intent:
            # Not delivery-related or too ambiguous → clarify
            replies = [self._reply(conversation, "clarify")]
            self.db.commit()
            return replies

        if intent == "stop":
            return self._opt_out(conversation, shipment)

        if intent == "reschedule":
            return self._reschedule(conversation, shipment, text, nlu.parse_offset(text), nlu.parse_slot(text))
        if intent == "address_update":
            return self._address(conversation, shipment, text, nlu.parse_address(text))
        if intent == "prepaid":
            if not self._allowed(shipment, "prepaid"):
                return self._handover(conversation)
            return self._ask_confirm(conversation, "prepaid", data_for_nlu(text), "confirm_prepaid")
        if intent == "refusal":
            return self._ask_confirm(conversation, "refusal", data_for_nlu(text), "confirm_rto")

        # Abuse → escalate politely, no TMS write.
        if intent == "abuse":
            conversation.outcome_action = "close_politely"
            conversation.state = ESCALATED
            reply = self._reply(conversation, "abuse", terminal=True)
            reply.escalated = True
            record(
                self.db,
                shipment_id=shipment.id,
                conversation_id=conversation.id,
                event_type="escalated_abuse",
                actor="system",
            )
            self.db.commit()
            return [reply]

        # Prohibited promise (refund/discount/etc.) → refuse, no TMS write.
        if intent == "no_promise":
            conversation.outcome_action = "no_promise"
            reply = self._reply(conversation, "no_promise", terminal=True)
            record(
                self.db,
                shipment_id=shipment.id,
                conversation_id=conversation.id,
                event_type="no_promise",
                actor="system",
            )
            self.db.commit()
            return [reply]

        # Off-topic / unrelated → redirect, no TMS write.
        if intent == "redirect":
            conversation.outcome_action = "redirect"
            reply = self._reply(conversation, "redirect", terminal=True)
            record(
                self.db,
                shipment_id=shipment.id,
                conversation_id=conversation.id,
                event_type="redirected",
                actor="system",
            )
            self.db.commit()
            return [reply]

        # Truly unclear → clarify.
        replies = [self._reply(conversation, "clarify")]
        self.db.commit()
        return replies

    def _reschedule(self, conversation, shipment, text: str, offset, slot) -> List[AgentReply]:
        if not self._allowed(shipment, "reschedule"):
            return self._handover(conversation)
        conversation.pending_action = "reschedule"
        chosen = nlu.today_ist() + timedelta(days=offset) if offset is not None else None
        if chosen and (offset < 0 or offset > 3 or chosen.weekday() == 6):
            conversation.pending_action = None
            conversation.state = COLLECTING_DETAILS
            self.db.commit()
            return [self._reply(conversation, "bad_date")]
        conversation.pending_action = "reschedule"
        conversation.state = AWAITING_CONFIRMATION
        conversation.pending_payload = {
            "date": str(chosen) if chosen else None,
            "slot": slot,
            "note": "Customer confirmed on chat",
        }
        self.db.commit()
        return [self._reply(conversation, "confirm_reschedule", awaiting=True,
                           date=str(chosen), slot=slot)]

    def _address(self, conversation, shipment, text: str, data) -> List[AgentReply]:
        if not self._allowed(shipment, "address_update"):
            return self._handover(conversation)
        found = nlu.parse_address(text)
        # data is an Address dataclass; normalise to a dict for merging.
        addr = {
            "line1": data.line1,
            "landmark": data.landmark,
            "pincode": data.pincode,
        }
        if found.line1 and re_has_digit(found.line1) and (not addr.get("line1") or len(found.line1) > 8):
            addr["line1"] = found.line1
        if found.landmark:
            addr["landmark"] = found.landmark
        elif (conversation.pending_action == "address_update" and not addr.get("landmark")
              and addr.get("line1") and not re_has_digit(text)):
            addr["landmark"] = text.strip(" .。")[:120]
        conversation.pending_action = "address_update"
        conversation.state = COLLECTING_DETAILS

        if found.pincode:
            addr.pop("pincode", None)
            if len(found.pincode) != 6:
                conversation.pending_payload = addr
                return [self._reply(conversation, "bad_pincode")]
            try:
                check = self.tms_service.tms_client.check_pincode(found.pincode)
            except Exception:
                conversation.pending_payload = addr
                return self._handover(conversation)
            if not check.serviceable:
                conversation.pending_payload = addr
                return [self._reply(conversation, "unserviceable", pincode=found.pincode)]
            addr["pincode"] = found.pincode

        conversation.pending_payload = addr
        missing = [k for k in ("line1", "landmark", "pincode") if not addr.get(k)]
        if missing:
            names = ", ".join(say(conversation.language or "en", k) for k in missing)
            return [self._reply(conversation, "ask_address", missing=names)]
        conversation.state = AWAITING_CONFIRMATION
        return [self._reply(conversation, "confirm_address", awaiting=True,
                           line1=addr["line1"], landmark=addr["landmark"], pincode=addr["pincode"])]

    def _ask_confirm(self, conversation, action, data, template) -> List[AgentReply]:
        conversation.pending_action = action
        conversation.pending_payload = data
        conversation.state = AWAITING_CONFIRMATION
        return [self._reply(conversation, template, awaiting=True)]

    def handle_confirmation(self, conversation_id: uuid.UUID, confirmed: bool) -> List[AgentReply]:
        conversation = get_conversation(self.db, conversation_id)
        if not conversation or conversation.state != AWAITING_CONFIRMATION:
            return []
        if not confirmed:
            conversation.state = WAITING_CUSTOMER
            conversation.pending_action = None
            conversation.pending_payload = {"city": (conversation.pending_payload or {}).get("city")}
            return [self._reply(conversation, "declined")]
        return self._execute(conversation, self.db.get(Shipment, conversation.shipment_id))

    def _execute(self, conversation, shipment) -> List[AgentReply]:
        action = conversation.pending_action
        data = conversation.pending_payload or {}
        if action == "reschedule":
            if not data.get("date"):
                conversation.state = COLLECTING_DETAILS
                return [self._reply(conversation, "ask_date")]
            if data["date"] < str(nlu.today_ist()):
                conversation.state = COLLECTING_DETAILS
                return [self._reply(conversation, "bad_date")]
            payload = {"date": data["date"], "slot": data["slot"], "note": "Customer confirmed on chat"}
        elif action == "address_update":
            payload = {"line1": data["line1"], "landmark": data["landmark"],
                       "city": data.get("city") or "", "pincode": data["pincode"]}
        elif action == "prepaid":
            payload = {"mode": "prepaid"}
        else:
            payload = {"reason": "Customer declined the order on chat"}

        conversation.state = ACTION_PENDING
        record(
            self.db,
            shipment_id=shipment.id,
            conversation_id=conversation.id,
            event_type="confirmation_received",
            actor="customer",
            payload_redacted={"action_type": action},
        )
        entry = self.tms_service.ensure_action(shipment, action, payload, customer_confirmed=True)
        result = self.tms_service.execute(uuid.UUID(entry.action_id), shipment.awb, action, payload)
        shipment.tms_status = f"{action}_{result.status}"
        conversation.outcome_action = GOLD[action]

        if result.succeeded:
            conversation.state = RTO_CONFIRMED if action == "refusal" else RESOLVED
            conversation.resolved_at = utc_now()
            values = {"date": payload["date"], "slot": payload["slot"]} if action == "reschedule" else {}
            reply = self._reply(conversation, DONE[action], terminal=True, **values)
            reply.action_succeeded, reply.action_reference = True, result.reference
        else:
            conversation.state = ESCALATED
            reply = self._reply(conversation, "uncertain", terminal=True)
            reply.escalated = True
        record(
            self.db,
            shipment_id=shipment.id,
            conversation_id=conversation.id,
            event_type="resolved" if result.succeeded else "escalated_tms_uncertain",
            actor="system",
            payload_redacted={"action_type": action},
        )
        return [reply]

    # ── Closers ──────────────────────────────────────────────────────────
    def _opt_out(self, conversation, shipment) -> List[AgentReply]:
        conversation.opted_out_at = utc_now()
        conversation.outcome_action = "opt_out"
        conversation.state = OPTED_OUT  # allowed from any state
        entry = self.tms_service.ensure_action(shipment, "opt_out", {}, customer_confirmed=True)
        self.tms_service.execute(uuid.UUID(entry.action_id), shipment.awb, "opt_out", {})
        record(
            self.db,
            shipment_id=shipment.id,
            conversation_id=conversation.id,
            event_type="opted_out",
            actor="customer",
        )
        return [self._reply(conversation, "opt_out", terminal=True)]

    def _close(self, conversation, state, template, event) -> AgentReply:
        conversation.state = state
        record(
            self.db,
            shipment_id=conversation.shipment_id,
            conversation_id=conversation.id,
            event_type=event,
            actor="system",
        )
        return self._reply(conversation, template, terminal=True)

    def _handover(self, conversation) -> List[AgentReply]:
        reply = self._close(conversation, ESCALATED, "handover", "escalated_to_human")
        reply.escalated = True
        return [reply]

    # ── Helpers ──────────────────────────────────────────────────────────
    def _allowed(self, shipment, action: str) -> bool:
        config = get_brand_config(self.db, shipment.brand_id or "default")
        return not (config and config.allowed_actions) or action in config.allowed_actions

    def _reply(self, conversation, key, *, awaiting=False, terminal=False, **values) -> AgentReply:
        reply = self._send(conversation, say(conversation.language or "en", key, **values))
        reply.awaiting_confirmation, reply.terminal = awaiting, terminal
        return reply

    def _send(self, conversation, text: str) -> AgentReply:
        create_message(self.db, conversation.id, "agent", text)
        record(
            self.db,
            shipment_id=conversation.shipment_id,
            conversation_id=conversation.id,
            event_type="message_sent",
            actor="agent",
        )
        return AgentReply(text=text, state=conversation.state)


def data_for_nlu(text: str) -> dict:
    return {
        "date_offset": nlu.parse_offset(text),
        "slot": nlu.parse_slot(text),
    }

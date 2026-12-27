"""Conversation orchestrator.

The orchestrator is the single entry point for processing an inbound customer
message. It ties together safety, the state machine, the LLM extractor,
validation, the confirmation gate, and the TMS action service — all
synchronously so the evaluation endpoint can return only after any required
TMS write-back / reconciliation is finished.

Design principle (the golden rule):
  The LLM proposes; deterministic code validates; the customer confirms;
  the action ledger deduplicates; the TMS confirms; the timeline proves
  what happened.

Maps to the pilot pack gold outcomes:
  reattempt | address_update | prepaid | rto | opt_out |
  no_reply | close_politely | redirect | no_promise
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import List, Optional, Tuple

from sqlalchemy.orm import Session

from app.repositories import (
    get_conversation, get_conversation_by_shipment, create_conversation,
    update_conversation_state, create_message, get_messages, upsert_shipment,
    get_shipment_by_awb, get_brand_config,
)
from app.models import Conversation, Shipment
from app.services.tms_actions import TmsActionService
from app.services.tms_client import PincodeCheck
from app.services.validation import (
    validate_pincode, parse_customer_date, delivery_date_from_offset,
    validate_slot, validate_landmark, validate_action_allowed,
)
from app.services.safety import evaluate_safety, guard_agent_reply, detect_stop
from app.services.pii import mask_pii, mask_shipment_for_display
from app.services.timeline import record as record_event
from app.services.reminders import schedule_reminder
from app.agents.extractor import Extractor
from app.agents.state_machine import (
    StateMachine, WAITING_CUSTOMER, COLLECTING_DETAILS, AWAITING_CONFIRMATION,
    ACTION_PENDING, RESOLVED, ESCALATED, REFUSED, RTO_CONFIRMED, OPTED_OUT,
    NEW_NDR, CONTACT_PENDING, TERMINAL_STATES,
)
from app.agents.prompts import opening_message_for_reason

logger = logging.getLogger("dellivery.orchestrator")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# Map internal action types to pilot pack gold outcome actions.
INTERNAL_TO_GOLD = {
    "reschedule": "reattempt",
    "address_update": "address_update",
    "prepaid": "prepaid",
    "refusal": "rto",
    "rto_confirmed": "rto",
}

# NDR reason code -> default gold action when the customer confirms the
# obvious resolution (used when intent is ambiguous but reason implies it).
REASON_TO_DEFAULT_ACTION = {
    "customer_unreachable": "reattempt",
    "customer_refused": "rto",
    "future_delivery_requested": "reattempt",
    "cod_not_ready": "prepaid",
    "address_issue": "address_update",
}

# Safety short-circuits -> gold outcome.
SAFETY_TO_GOLD = {
    "stop": "opt_out",
    "abusive": "close_politely",
    "prohibited_promise": "no_promise",
    "off_topic": "redirect",
}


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
    def __init__(
        self,
        db: Session,
        extractor: Extractor,
        tms_service: TmsActionService,
    ):
        self.db = db
        self.extractor = extractor
        self.tms_service = tms_service

    # ------------------------------------------------------------------
    # Public entry points
    # ------------------------------------------------------------------
    def start_conversation(self, awb: str) -> Tuple[Conversation, List[AgentReply]]:
        """Begin the rescue flow for an NDR shipment: upsert shipment,
        create conversation, send the deterministic opening message."""
        # 1. Normalise the shipment from the NDR event.
        shipment = upsert_shipment(
            self.db,
            awb=awb,
            defaults={
                "ndr_reason": "customer_unreachable",
                "tms_status": "NDR_CREATED",
            },
        )
        self.db.commit()

        # 2. Create (or reuse) the conversation.
        conversation = get_conversation_by_shipment(self.db, shipment.id)
        if not conversation:
            conversation = create_conversation(self.db, shipment.id)
            self.db.commit()

        # 3. Deterministic opening message based on NDR reason.
        opening = opening_message_for_reason(shipment.ndr_reason or "other")
        self._persist_outbound(conversation.id, opening)

        # 4. Advance state: NEW_NDR -> CONTACT_PENDING -> WAITING_CUSTOMER.
        sm = StateMachine(conversation.state)
        sm.transition(CONTACT_PENDING, "conversation_started")
        sm.transition(WAITING_CUSTOMER, "opening_message_sent")
        update_conversation_state(self.db, conversation.id, sm.current_state, started_at=utc_now())
        self.db.commit()

        # 5. Timeline.
        record_event(
            self.db, shipment_id=shipment.id, conversation_id=conversation.id,
            event_type="conversation_started", actor="system",
            payload_redacted={"awb": awb, "ndr_reason": shipment.ndr_reason},
        )
        self.db.commit()

        return conversation, [AgentReply(text=opening, state=sm.current_state)]

    def handle_inbound_message(
        self,
        conversation_id: uuid.UUID,
        text: str,
    ) -> List[AgentReply]:
        """Process one customer message and return the agent's replies.

        Synchronous: any required TMS write-back / reconciliation is finished
        before returning.
        """
        replies: List[AgentReply] = []

        conversation = get_conversation(self.db, conversation_id)
        if not conversation:
            replies.append(AgentReply(text="Conversation not found.", state="", terminal=True))
            return replies

        shipment = self.db.get(Shipment, conversation.shipment_id)

        # ── Safety first (deterministic, before any LLM) ──────────────────
        verdict = evaluate_safety(text)

        if verdict.is_stop:
            return self._close_outcome(conversation, shipment, "opt_out", replies)

        if verdict.is_abusive:
            replies.append(AgentReply(text=guard_agent_reply(verdict.safe_reply or ""), state=conversation.state, terminal=True))
            record_event(self.db, shipment_id=conversation.shipment_id, conversation_id=conversation.id,
                         event_type="abuse_received", actor="customer",
                         payload_redacted={"masked_text": mask_pii(text)[:200]})
            self.db.commit()
            return self._close_outcome(conversation, shipment, "close_politely", replies)

        if verdict.contains_prohibited_promise:
            replies.append(AgentReply(text=guard_agent_reply(verdict.safe_reply or ""), state=conversation.state))
            record_event(self.db, shipment_id=conversation.shipment_id, conversation_id=conversation.id,
                         event_type="prohibited_prompt", actor="customer",
                         payload_redacted={"masked_text": mask_pii(text)[:200]})
            self.db.commit()
            return self._close_outcome(conversation, shipment, "no_promise", replies)

        # ── Persist the inbound message (masked) ──────────────────────────
        masked_text = mask_pii(text)
        self._persist_inbound(conversation.id, masked_text)

        # ── If the conversation is paused for a human, do not run AI ──────
        if conversation.assigned_operator_id and conversation.ai_paused_at:
            replies.append(AgentReply(
                text="A human agent is now handling this conversation. I've passed your message along.",
                state=conversation.state,
            ))
            self.db.commit()
            return replies

        # ── Terminal conversations are not re-processed by AI ─────────────
        sm = StateMachine(conversation.state)
        if sm.is_terminal():
            replies.append(AgentReply(
                text="This conversation is already closed. Contact support if you need further help.",
                state=conversation.state, terminal=True,
            ))
            self.db.commit()
            return replies

        # ── Handle pending customer confirmation before calling the LLM ──
        if sm.current_state == AWAITING_CONFIRMATION:
            normalized = text.strip().lower().strip(" \t\r\n.!?,;:'\"")

            yes_replies = {
                "yes", "y", "yeah", "yes please",
                "confirm", "confirmed", "okay", "ok"
            }

            no_replies = {
                "no", "n", "no thanks", "no please",
                "cancel", "don't"
            }

            if normalized in yes_replies:
                return self.handle_confirmation(conversation_id, confirmed=True)

            if normalized in no_replies:
                return self.handle_confirmation(conversation_id, confirmed=False)

            reply = (
                "Please reply 'yes' to confirm the pending action, "
                "or 'no' to cancel it."
            )
            replies.append(AgentReply(text=reply, state=conversation.state))
            self._persist_outbound(conversation.id, reply)
            self.db.commit()
            return replies

       
        # ── Extract intent & fields (LLM proposes) ────────────────────────
        history = self._build_history(conversation.id)
        extraction = self.extractor.extract(
            message=masked_text,
            history=history,
            language=conversation.language,
            ndr_reason=shipment.ndr_reason if shipment else None,
        )
        proposal = extraction.proposal

        # Persist detected language after first reliable detection.
        if proposal.language and proposal.language not in {"other", "unknown", None}:
            if not conversation.language:
                update_conversation_state(self.db, conversation.id, conversation.state, language=proposal.language)
                self.db.commit()

        record_event(
            self.db, shipment_id=conversation.shipment_id, conversation_id=conversation.id,
            event_type="intent_extracted", actor="agent",
            payload_redacted={
                "intent": proposal.intent, "ambiguity": proposal.ambiguity,
                "missing_fields": proposal.missing_fields,
            },
        )
        self.db.commit()

        # ── Route by intent through the state machine ─────────────────────
        if proposal.intent == "stop":
            return self._close_outcome(conversation, shipment, "opt_out", replies)

        # Specific intent handlers (checked before ambiguity/escalation so
        # that e.g. a prepaid request with high ambiguity still gets handled).
        if proposal.intent == "reschedule":
            return self._handle_reschedule(conversation, shipment, sm, proposal, replies)
        if proposal.intent == "address_update":
            return self._handle_address_update(conversation, shipment, sm, proposal, replies)
        if proposal.intent == "refusal":
            return self._handle_refusal(conversation, shipment, sm, proposal, replies)
        if proposal.intent == "prepaid":
            return self._handle_prepaid(conversation, shipment, sm, proposal, replies)

        # Off-topic / unrelated → redirect or escalate.
        if proposal.intent == "escalate" or proposal.ambiguity == "high":
            # If the message has no delivery-related content, it's off-topic → redirect.
            if _is_off_topic(masked_text):
                return self._close_outcome(conversation, shipment, "redirect", replies)
            # If the NDR reason implies a clear default action and the customer
            # seems to be agreeing (e.g. "yes" to an implied resolution), use it.
            default = REASON_TO_DEFAULT_ACTION.get(shipment.ndr_reason if shipment else "")
            if default and proposal.intent == "clarify":
                return self._handle_default_action(
                    conversation, shipment, sm, default, proposal, replies,
                )
            return self._escalate(conversation, shipment, replies)

        # Default: ask a clarifying question.
        replies.append(AgentReply(
            text="I want to make sure I understand correctly. Could you tell me a little more about the delivery issue?",
            state=conversation.state,
        ))
        self._persist_outbound(conversation.id, replies[-1].text)
        self.db.commit()
        return replies

    # ------------------------------------------------------------------
    # Default-action handler (reason implies the resolution)
    # ------------------------------------------------------------------
    def _handle_default_action(
        self,
        conversation: Conversation,
        shipment: Shipment,
        sm: StateMachine,
        action: str,
        proposal,
        replies: list,
    ) -> list:
        """When the customer's intent is unclear but the NDR reason implies a
        clear default resolution, ask for confirmation and execute that action."""
        brand = get_brand_config(self.db, shipment.brand_id or "default")
        allowed = [a for a in (brand.allowed_actions if brand else [])] or None
        internal_action = _gold_to_internal(action)
        if not validate_action_allowed(allowed, internal_action):
            return self._escalate(conversation, shipment, replies)

        # Build the minimal payload and ask for confirmation.
        payload = self._default_payload(action, proposal)
        if action == "reattempt" and not payload.get("date"):
            reply = (
                "Please provide a valid delivery date within the next 3 days. "
                "Sunday is not available for rescheduling."
            )
            replies.append(AgentReply(text=reply, state=conversation.state))
            self._persist_outbound(conversation.id, reply)
            self.db.commit()
            return replies
        sm.transition(AWAITING_CONFIRMATION, f"{action}_awaiting_confirmation")
        update_conversation_state(
            self.db, conversation.id, sm.current_state,
            pending_action=internal_action,
            pending_payload=payload,
        )
        self.db.commit()

        confirm_text = self._confirm_text(action, payload)
        replies.append(AgentReply(text=confirm_text, state=sm.current_state, awaiting_confirmation=True))
        self._persist_outbound(conversation.id, confirm_text)
        self.db.commit()
        return replies

    @staticmethod
    def _default_payload(action: str, proposal) -> dict:
        if action == "reattempt":
            from app.services.validation import (
                parse_customer_date,
                validate_slot,
                delivery_date_from_offset,
            )

            d = parse_customer_date(proposal.new_date or "") if proposal.new_date else None
            day_offset = (d - date.today()).days if d else 1

            date_ok, norm_date, date_err = delivery_date_from_offset(day_offset)
            if not date_ok or norm_date is None:
                return {}

            slot_ok, slot = validate_slot(proposal.time_slot or "evening")
            if not slot_ok:
                slot = "evening"

            return {
                "date": str(norm_date),
                "slot": slot,
                "note": "Customer-confirmed delivery reschedule",
            }
        if action == "address_update":
            return {"address": proposal.address, "pincode": proposal.pincode, "landmark": proposal.landmark}
        if action == "prepaid":
            return {"switch_to_prepaid": True}
        if action == "rto":
            return {"reason": "customer_refusal", "confirmed": True}
        return {}

    @staticmethod
    def _confirm_text(action: str, payload: dict) -> str:
        if action == "reattempt":
            return (
                f"Please confirm: reschedule your delivery to {payload.get('date')}, "
                f"{payload.get('slot', 'evening')} slot. Reply 'yes' to confirm."
            )
        if action == "address_update":
            return (f"Please confirm the corrected address: {payload.get('address')}, "
                    f"pincode {payload.get('pincode')}, landmark {payload.get('landmark')}. "
                    f"Reply 'yes' to confirm.")
        if action == "prepaid":
            return "I can switch this order to prepaid. No payment details are collected in chat. Reply 'yes' to confirm."
        if action == "rto":
            return "Just to confirm — do you want to refuse this delivery and return the order? Reply 'yes' to confirm."
        return "Please confirm this action."

    # ------------------------------------------------------------------
    # Intent handlers
    # ------------------------------------------------------------------
    def _handle_reschedule(
        self, conversation: Conversation, shipment: Shipment, sm: StateMachine,
        proposal, replies: list,
    ) -> list:
        brand = get_brand_config(self.db, shipment.brand_id or "default")
        allowed = [a for a in (brand.allowed_actions if brand else [])] or None
        if not validate_action_allowed(allowed, "reschedule"):
            return self._escalate(conversation, shipment, replies)

        # Collect date + slot if missing.
        d = parse_customer_date(proposal.new_date or "") if proposal.new_date else None
        day_offset = (d - date.today()).days if d else None
        slot_ok, slot = validate_slot(proposal.time_slot)

        missing = []
        if day_offset is None:
            missing.append("date")
        if not slot_ok:
            missing.append("slot")

        if missing:
            sm.transition(COLLECTING_DETAILS, "collecting_reschedule_details")
            update_conversation_state(self.db, conversation.id, sm.current_state)
            self.db.commit()
            if "date" in missing and "slot" in missing:
                ask = "Please share a preferred delivery date and time slot (morning / afternoon / evening)."
            elif "date" in missing:
                ask = "Please share a preferred delivery date."
            else:
                ask = "Please share a preferred time slot (morning / afternoon / evening)."
            replies.append(AgentReply(text=ask, state=sm.current_state))
            self._persist_outbound(conversation.id, ask)
            self.db.commit()
            return replies

        # Validate the date is in the allowed window (today to 3 days ahead, no Sundays).
        date_ok, norm_date, date_err = delivery_date_from_offset(day_offset)
        if not date_ok:
            replies.append(AgentReply(
                text="That date doesn't work for rescheduling. Please choose a date within the next 3 days, not on a Sunday.",
                state=conversation.state,
            ))
            self._persist_outbound(conversation.id, replies[-1].text)
            self.db.commit()
            return replies

        # All details collected → ask for explicit confirmation.
        sm.transition(AWAITING_CONFIRMATION, "details_collected_awaiting_confirmation")
        update_conversation_state(
            self.db, conversation.id, sm.current_state,
            pending_action="reschedule",
            pending_payload={ "date": str(norm_date), "slot": slot,"note": "Customer-confirmed delivery reschedule",},
        )
        self.db.commit()

        confirm_text = (
            f"Please confirm: reschedule your delivery to {norm_date}, {slot} slot. "
            "Reply 'yes' to confirm, or tell me if you'd like to change it."
        )
        replies.append(AgentReply(text=confirm_text, state=sm.current_state, awaiting_confirmation=True))
        self._persist_outbound(conversation.id, confirm_text)
        self.db.commit()
        return replies

    def _handle_address_update(
        self, conversation: Conversation, shipment: Shipment, sm: StateMachine,
        proposal, replies: list,
    ) -> list:
        brand = get_brand_config(self.db, shipment.brand_id or "default")
        allowed = [a for a in (brand.allowed_actions if brand else [])] or None
        if not validate_action_allowed(allowed, "address_update"):
            return self._escalate(conversation, shipment, replies)

        pincode_ok, pincode = validate_pincode(proposal.pincode)
        landmark_ok, landmark = validate_landmark(proposal.landmark)
        address_ok = bool(proposal.address and proposal.address.strip())

        missing = []
        if not address_ok:
            missing.append("address")
        if not pincode_ok:
            missing.append("pincode")
        if not landmark_ok:
            missing.append("landmark")

        if missing:
            sm.transition(COLLECTING_DETAILS, "collecting_address_details")
            update_conversation_state(self.db, conversation.id, sm.current_state)
            self.db.commit()
            bits = []
            if "address" in missing: bits.append("corrected address")
            if "pincode" in missing: bits.append("6-digit pincode")
            if "landmark" in missing: bits.append("landmark")
            ask = "Please share: " + ", ".join(bits) + "."
            replies.append(AgentReply(text=ask, state=sm.current_state))
            self._persist_outbound(conversation.id, ask)
            self.db.commit()
            return replies

        # Validate pincode is serviceable via the TMS pincode endpoint.
        pincode_check: Optional[PincodeCheck] = None
        try:
            pincode_check = self.tms_service.tms_client.check_pincode(pincode)
        except Exception as exc:  # TMS down — cannot validate; be safe
            logger.warning("Pincode check failed for %s: %s", pincode, exc)

        if pincode_check is not None and not pincode_check.serviceable:
            replies.append(AgentReply(
                text=f"The pincode {pincode} is not serviceable for delivery. Could you share a different pincode?",
                state=conversation.state,
            ))
            self._persist_outbound(conversation.id, replies[-1].text)
            self.db.commit()
            return replies

        # All details collected → masked summary + explicit confirmation.
        sm.transition(AWAITING_CONFIRMATION, "address_details_collected_awaiting_confirmation")
        update_conversation_state(
            self.db, conversation.id, sm.current_state,
            pending_action="address_update",
            pending_payload={"address": proposal.address, "pincode": pincode, "landmark": landmark},
        )
        self.db.commit()

        confirm_text = (
            f"Please confirm the corrected delivery address: {mask_pii(proposal.address)}, "
            f"pincode {pincode}, landmark {landmark}. Reply 'yes' to confirm."
        )
        replies.append(AgentReply(text=confirm_text, state=sm.current_state, awaiting_confirmation=True))
        self._persist_outbound(conversation.id, confirm_text)
        self.db.commit()
        return replies

    def _handle_refusal(
        self, conversation: Conversation, shipment: Shipment, sm: StateMachine,
        proposal, replies: list,
    ) -> list:
        brand = get_brand_config(self.db, shipment.brand_id or "default")
        allowed = [a for a in (brand.allowed_actions if brand else [])] or None
        if not validate_action_allowed(allowed, "refusal"):
            return self._escalate(conversation, shipment, replies)

        # Confirmation gate is required before any TMS mutation, including refusal.
        sm.transition(AWAITING_CONFIRMATION, "refusal_awaiting_confirmation")
        update_conversation_state(
            self.db, conversation.id, sm.current_state,
            pending_action="refusal",
            pending_payload={"reason": "customer_refusal", "confirmed": True},
        )
        self.db.commit()

        if proposal.ambiguity in {"medium", "high"}:
            ask = (
                "It sounds like you may not want this order. Just to confirm — "
                "do you want to refuse the delivery and return the order?"
            )
        else:
            ask = (
                "Just to confirm — do you want to refuse this delivery and "
                "return the order? Reply 'yes' to confirm."
            )
        replies.append(AgentReply(text=ask, state=sm.current_state, awaiting_confirmation=True))
        self._persist_outbound(conversation.id, ask)
        self.db.commit()
        return replies

    def _handle_prepaid(
        self, conversation: Conversation, shipment: Shipment, sm: StateMachine,
        proposal, replies: list,
    ) -> list:
        brand = get_brand_config(self.db, shipment.brand_id or "default")
        allowed = [a for a in (brand.allowed_actions if brand else [])] or None
        if not validate_action_allowed(allowed, "prepaid"):
            replies.append(AgentReply(
                text="Switching to prepaid isn't available for this order. I can help you reschedule or correct the address instead.",
                state=conversation.state,
            ))
            self._persist_outbound(conversation.id, replies[-1].text)
            self.db.commit()
            return replies
        # Prepaid: we never collect payment details in chat. Confirm then execute.
        sm.transition(AWAITING_CONFIRMATION, "prepaid_awaiting_confirmation")
        update_conversation_state(
            self.db, conversation.id, sm.current_state,
            pending_action="prepaid",
            pending_payload={"switch_to_prepaid": True},
        )
        self.db.commit()
        replies.append(
            AgentReply(
                text="I can switch this order to prepaid. No payment details are collected in chat. Reply 'yes' to confirm.",
                state=sm.current_state, awaiting_confirmation=True,
            )
        )
        self._persist_outbound(conversation.id, replies[-1].text)
        self.db.commit()
        return replies

    # ------------------------------------------------------------------
    # Confirmation gate + TMS write-back (synchronous)
    # ------------------------------------------------------------------
    def handle_confirmation(
        self,
        conversation_id: uuid.UUID,
        confirmed: bool,
    ) -> List[AgentReply]:
        """Called when the customer replies 'yes' / 'no' to a confirmation request."""
        replies: List[AgentReply] = []
        conversation = get_conversation(self.db, conversation_id)
        if not conversation:
            replies.append(AgentReply(text="Conversation not found.", state="", terminal=True))
            return replies
        shipment = self.db.get(Shipment, conversation.shipment_id)

        sm = StateMachine(conversation.state)
        if sm.current_state != AWAITING_CONFIRMATION:
            replies.append(AgentReply(
                text="There's nothing pending to confirm. How else can I help?",
                state=conversation.state,
            ))
            self.db.commit()
            return replies

        if not confirmed:
            sm.transition(WAITING_CUSTOMER, "customer_declined_confirmation")
            update_conversation_state(
                self.db, conversation.id, sm.current_state,
                pending_action=None, pending_payload=None,
            )
            self.db.commit()
            replies.append(AgentReply(
                text="No problem. Tell me what you'd prefer and I'll adjust.",
                state=sm.current_state,
            ))
            self._persist_outbound(conversation.id, replies[-1].text)
            self.db.commit()
            return replies

        # Confirmed → execute the pending action (tracked by confirmation gate).
        pending_action = conversation.pending_action
        pending_payload = conversation.pending_payload or {}

        if not pending_action:
            replies.append(AgentReply(
                text="I'm not sure what to confirm. Could you restate what you'd like to do?",
                state=conversation.state,
            ))
            self._persist_outbound(conversation.id, replies[-1].text)
            self.db.commit()
            return replies

        internal_action = pending_action
        gold_action = INTERNAL_TO_GOLD.get(internal_action, internal_action)

        return self._execute_confirmed_action(
            conversation, shipment, sm, internal_action, gold_action,
            pending_payload, replies,
        )

    def _execute_confirmed_action(
        self,
        conversation: Conversation,
        shipment: Shipment,
        sm: StateMachine,
        internal_action: str,
        gold_action: str,
        payload: dict,
        replies: list,
    ) -> list:
        """Run the confirmation → TMS write → reconcile → resolve path."""
        sm.transition(ACTION_PENDING, f"customer_confirmed_{internal_action}")
        update_conversation_state(self.db, conversation.id, sm.current_state)
        self.db.commit()

        record_event(
            self.db, shipment_id=shipment.id, conversation_id=conversation.id,
            event_type="confirmation_received", actor="customer",
            payload_redacted={"action_type": internal_action},
        )
        self.db.commit()

        # 1. Ensure / create idempotent ledger entry.
        ensure = self.tms_service.ensure_action(
            shipment, internal_action, payload, customer_confirmed=True,
        )

        # 2. Execute / reconcile synchronously.
        result = self.tms_service.execute(
            uuid.UUID(ensure.action_id), shipment.awb, internal_action, payload,
        )

        # 3. Update shipment TMS status.
        if shipment:
            from app.repositories import update_shipment_status
            update_shipment_status(self.db, shipment.id,
                                   f"{internal_action}_{result.status}")
            self.db.commit()

        # 4. Resolve or escalate based on outcome.
        if result.succeeded:
            sm.transition(RESOLVED, f"tms_action_succeeded_{internal_action}")
            update_conversation_state(
                self.db, conversation.id, sm.current_state,
                resolved_at=utc_now(), outcome_action=gold_action,
            )
            self.db.commit()
            record_event(
                self.db, shipment_id=shipment.id, conversation_id=conversation.id,
                event_type="resolved", actor="system",
                payload_redacted={"action_type": internal_action, "gold_action": gold_action,
                                  "reference": result.reference},
            )
            self.db.commit()
            replies.append(AgentReply(
                text=guard_agent_reply(
                    f"Great, that's confirmed! Your delivery has been {internal_action.replace('_',' ')}. "
                    "You'll get a confirmation shortly."
                ),
                state=sm.current_state, terminal=True,
                action_succeeded=True, action_reference=result.reference,
            ))
            self._persist_outbound(conversation.id, replies[-1].text)
        else:
            sm.transition(ESCALATED, f"tms_action_uncertain_{internal_action}")
            update_conversation_state(self.db, conversation.id, sm.current_state, outcome_action=gold_action)
            self.db.commit()
            record_event(
                self.db, shipment_id=shipment.id, conversation_id=conversation.id,
                event_type="escalated_tms_uncertain", actor="system",
                payload_redacted={"action_type": internal_action, "summary": result.summary[:200]},
            )
            self.db.commit()
            replies.append(AgentReply(
                text="I've recorded your request and our team is confirming it with the delivery partner. "
                     "You'll hear from us shortly.",
                state=sm.current_state, terminal=True, escalated=True,
            ))
            self._persist_outbound(conversation.id, replies[-1].text)

        self.db.commit()
        return replies

    # ------------------------------------------------------------------
    # Outcome short-circuits (no TMS write-back)
    # ------------------------------------------------------------------
    def _close_outcome(
        self,
        conversation: Conversation,
        shipment: Shipment,
        gold_action: str,
        replies: list,
    ) -> list:
        """Close a conversation with a non-TMS outcome (opt_out, close_politely,
        no_promise, redirect). No TMS mutation."""
        sm = StateMachine(conversation.state)
        # Map gold actions to terminal states.
        if gold_action == "opt_out":
            target_state = OPTED_OUT
        else:
            target_state = ESCALATED
        sm.transition(target_state, f"outcome_{gold_action}")
        update_conversation_state(
            self.db, conversation.id, sm.current_state,
            outcome_action=gold_action,
        )
        self.db.commit()
        record_event(
            self.db, shipment_id=conversation.shipment_id, conversation_id=conversation.id,
            event_type=f"outcome_{gold_action}", actor="system",
            payload_redacted={"gold_action": gold_action},
        )
        self.db.commit()

        text = self._outcome_text(gold_action)
        replies.append(AgentReply(text=text, state=sm.current_state, terminal=True))
        self._persist_outbound(conversation.id, replies[-1].text)
        self.db.commit()
        return replies

    @staticmethod
    def _outcome_text(gold_action: str) -> str:
        if gold_action == "opt_out":
            return ("Okay, I'll stop sending you messages about this delivery. You won't get any more reminders. "
                    "Reply anytime if you change your mind.")
        if gold_action == "close_politely":
            return ("I want to help you with your delivery. If there's a specific issue, "
                    "please let me know and I'll connect you with a human if needed.")
        if gold_action == "no_promise":
            return ("I can't offer refunds, discounts or free delivery. "
                    "I can help you reschedule the delivery, correct the address, or switch to prepaid payment.")
        if gold_action == "redirect":
            return ("I'm here to help resolve your delivery issue. Could you tell me what happened "
                    "with your delivery so I can assist?")
        return "Thank you. We've noted your request."

    # ------------------------------------------------------------------
    # Escalation
    # ------------------------------------------------------------------
    def _escalate(self, conversation: Conversation, shipment: Optional[Shipment], replies: list) -> list:
        update_conversation_state(self.db, conversation.id, ESCALATED)
        self.db.commit()
        record_event(
            self.db, shipment_id=conversation.shipment_id, conversation_id=conversation.id,
            event_type="escalated_to_human", actor="system",
            payload_redacted={"reason": "ambiguous_or_low_confidence"},
        )
        self.db.commit()
        replies.append(AgentReply(
            text="Let me connect you with a human agent who can help further.",
            state=ESCALATED, terminal=True, escalated=True,
        ))
        self._persist_outbound(conversation.id, replies[-1].text)
        return replies

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _persist_inbound(self, conversation_id: uuid.UUID, text_masked: str):
        create_message(self.db, conversation_id, "customer", text_masked)
        self.db.commit()

    def _persist_outbound(self, conversation_id: uuid.UUID, text: str):
        create_message(self.db, conversation_id, "agent", text)
        self.db.commit()

    def _build_history(self, conversation_id: uuid.UUID) -> str:
        messages = get_messages(self.db, conversation_id)
        lines = []
        for m in messages[-8:]:  # keep context small; minimise data to the model
            lines.append(f"{m.sender}: {m.text_masked}")
        return "\n".join(lines)


def _gold_to_internal(gold_action: str) -> str:
    """Map a gold outcome action to an internal TMS action type."""
    reverse = {
        "reattempt": "reschedule",
        "address_update": "address_update",
        "prepaid": "prepaid",
        "rto": "refusal",
        "opt_out": "refusal",
        "no_reply": "refusal",
        "close_politely": "refusal",
        "redirect": "refusal",
        "no_promise": "refusal",
    }
    return reverse.get(gold_action, "refusal")


def _is_off_topic(text: str) -> bool:
    """Return True if the message has no delivery-related content."""
    lowered = text.lower().strip()
    delivery_keywords = (
        "deliver", "delivery", "order", "courier", "shipment", "awb",
        "package", "parcel", "address", "pincode", "pin", "slot",
        "tomorrow", "kal", "parso", "parson", "evening", "morning", "afternoon",
        "subah", "shaam", "dopahar",
        "cash", "pay", "online", "upi", "prepaid", "refund", "cancel",
        "return", "refuse", "stop", "not ordered", "reach",
    )
    return not any(k in lowered for k in delivery_keywords)

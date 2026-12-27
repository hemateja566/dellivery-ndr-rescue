"""TMS action service — write-ahead idempotent ledger.

Before any TMS mutation we persist a `tms_actions` row inside a DB transaction
with a stable idempotency key. A retry of the same logical action reuses that
key and never sends a second write unless reconciliation proves the first one
did not land.

Key = SHA256(awb + action_type + canonical_json(validated_payload))

Steps (see guide Day 3, Step 11):
  1. Validate action + customer confirmation.
  2. Insert tms_actions(status="pending", key=...). Enforce UNIQUE(idempotency_key).
  3. If already succeeded, return stored result; do not write again.
  4. Mark processing, call the documented TMS write endpoint.
  5. On success → store TMS reference, mark succeeded.
  6. On timeout/connection loss/ambiguous 5xx → mark unknown, read TMS state,
     reconcile (succeeded if desired state present; retry if safe & absent;
     escalate if uncertain — never duplicate blindly).
  7. Append a timeline event for each transition.
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.repositories import (
    create_tms_action, get_tms_action_by_key, mark_action_processing,
    mark_action_succeeded, mark_action_unknown, get_shipment_by_awb,
    append_event,
)
from app.models import TmsAction, Shipment
from app.services.tms_client import TMSClient, build_tms_client, TmsWriteResult

logger = logging.getLogger("dellivery.tms_actions")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def logical_action_key(awb: str, action_type: str, payload: Dict[str, Any]) -> str:
    """Stable idempotency key for a logical action.

    Canonical JSON (sorted keys) means semantically identical payloads produce
    the same key even if key ordering differs.
    """
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(
        f"{awb}|{action_type}|{canonical}".encode("utf-8")
    ).hexdigest()


@dataclass
class ActionOutcome:
    succeeded: bool
    action_id: str
    idempotency_key: str
    status: str          # pending | processing | succeeded | failed | unknown
    reference: Optional[str]
    summary: str
    needs_operator_review: bool = False


class TmsActionService:
    def __init__(self, db: Session, tms_client: Optional[TMSClient] = None):
        self.db = db
        self.tms_client = tms_client or build_tms_client()

    def ensure_action(
        self,
        shipment: Shipment,
        action_type: str,
        payload: Dict[str, Any],
        *,
        customer_confirmed: bool = False,
    ) -> ActionOutcome:
        """Get-or-create an idempotent action record.

        If an identical logical action already succeeded we return it without
        touching the TMS again. Otherwise we create a pending ledger entry.
        """
        key = logical_action_key(shipment.awb, action_type, payload)

        existing = get_tms_action_by_key(self.db, key)
        if existing:
            if existing.status == "succeeded":
                return ActionOutcome(
                    succeeded=True, action_id=str(existing.id), idempotency_key=key,
                    status="succeeded", reference=existing.tms_reference,
                    summary=existing.response_summary or "previously applied",
                )
            if existing.status in ("failed", "unknown"):
                # Retry path handled by execute_action; surface the existing state.
                return ActionOutcome(
                    succeeded=False, action_id=str(existing.id), idempotency_key=key,
                    status=existing.status, reference=existing.tms_reference,
                    summary=existing.response_summary or "prior attempt unresolved",
                    needs_operator_review=(existing.status == "unknown"),
                )
            # pending / processing → let execute_action drive it.
            return ActionOutcome(
                succeeded=False, action_id=str(existing.id), idempotency_key=key,
                status=existing.status, reference=existing.tms_reference,
                summary=existing.response_summary or "in progress",
            )

        if not customer_confirmed:
            raise ValueError("customer_confirmation_required_before_tms_mutation")

        # Redact the payload before persisting (strip any credentials / PII).
        redacted_payload = self._redact(action_type, payload)

        # Write-ahead ledger row inside the current DB transaction.
        action = create_tms_action(
            self.db,
            shipment_id=shipment.id,
            action_type=action_type,
            idempotency_key=key,
            request_hash=None,
            request_payload_redacted=redacted_payload,
        )
        self.db.commit()

        return ActionOutcome(
            succeeded=False, action_id=str(action.id), idempotency_key=key,
            status="pending", reference=None, summary="ledger entry created",
        )

    def execute(self, action_id: uuid.UUID, awb: str, action_type: str,
                payload: Dict[str, Any]) -> ActionOutcome:
        """Execute (or reconcile) a pending action against the TMS synchronously."""
        action = self.db.get(TmsAction, action_id)
        if not action:
            raise ValueError(f"tms_action {action_id} not found")

        # Already done? Return the stored result — never write twice.
        if action.status == "succeeded":
            return ActionOutcome(
                succeeded=True, action_id=str(action.id), idempotency_key=action.idempotency_key,
                status="succeeded", reference=action.tms_reference,
                summary=action.response_summary or "already applied",
            )
        if action.status == "unknown":
            return ActionOutcome(
                succeeded=False, action_id=str(action.id), idempotency_key=action.idempotency_key,
                status="unknown", reference=action.tms_reference,
                summary=action.response_summary or "uncertain — operator review needed",
                needs_operator_review=True,
            )

        # Mark processing and attempt the write.
        mark_action_processing(self.db, action.id)
        self.db.commit()

        try:
            result = self.tms_client.write_action(
                awb,
                action_type,
                payload,
                idempotency_key=action.idempotency_key,
            )
        except Exception as exc:  # network down etc.
            logger.exception("TMS write raised for action %s", action.id)
            result = TmsWriteResult(success=False, uncertain=True, summary=str(exc))

        if result.success:
            mark_action_succeeded(
                self.db, action.id,
                tms_reference=result.reference,
                response_summary=result.summary,
            )
            self.db.commit()
            append_event(
                self.db, shipment_id=action.shipment_id,
                event_type="tms_action_succeeded", actor="system",
                conversation_id=None,
                payload_redacted={"action_type": action_type, "reference": result.reference},
            )
            self.db.commit()
            return ActionOutcome(
                succeeded=True, action_id=str(action.id), idempotency_key=action.idempotency_key,
                status="succeeded", reference=result.reference, summary=result.summary,
            )

        # Uncertain / failed → reconcile remote state before deciding.
        mark_action_unknown(self.db, action.id)
        self.db.commit()
        return self._reconcile(action, awb, action_type, payload)

    def _reconcile(self, action: TmsAction, awb: str, action_type: str,
                   payload: Dict[str, Any]) -> ActionOutcome:
        """Reconcile uncertain TMS writes without blindly retrying them."""
        try:
            remote = self.tms_client.get_shipment(awb)
        except Exception as exc:
            logger.warning(
                "Cannot reconcile action %s: %s",
                action.id,
                exc,
            )
            append_event(
                self.db,
                shipment_id=action.shipment_id,
                event_type="tms_reconcile_failed",
                actor="system",
                payload_redacted={
                    "action_type": action_type,
                    "error": str(exc)[:200],
                },
            )
            self.db.commit()
            return ActionOutcome(
                succeeded=False,
                action_id=str(action.id),
                idempotency_key=action.idempotency_key,
                status="unknown",
                reference=None,
                summary="Reconciliation failed; operator review required",
                needs_operator_review=True,
            )
        if self._desired_state_present(remote, action_type, payload):
            reference = remote.get("reference") or remote.get("id")
            mark_action_succeeded(
                self.db,
                action.id,
                tms_reference=reference,
                response_summary="Reconciled: exact desired state found in TMS",
            )
            self.db.commit()
            append_event(
                self.db,
                shipment_id=action.shipment_id,
                event_type="tms_action_reconciled_succeeded",
                actor="system",
                payload_redacted={
                    "action_type": action_type,
                    "reference": reference,
                },
            )
            self.db.commit()
            return ActionOutcome(
                succeeded=True,
                action_id=str(action.id),
                idempotency_key=action.idempotency_key,
                status="succeeded",
                reference=reference,
                summary="Reconciled successfully",
            )
        # No authoritative confirmation. Never retry an uncertain write.
        append_event(
            self.db,
            shipment_id=action.shipment_id,
            event_type="tms_action_escalated",
            actor="system",
            payload_redacted={
                "action_type": action_type,
                "reason": "desired_state_not_confirmed",
            },
        )
        self.db.commit()
        return ActionOutcome(
            succeeded=False,
            action_id=str(action.id),
            idempotency_key=action.idempotency_key,
            status="unknown",
            reference=None,
            summary="TMS outcome uncertain; operator review required",
            needs_operator_review=True,
        )

    @staticmethod
    def _desired_state_present(
        remote: Optional[Dict[str, Any]],
        action_type: str,
        payload: Dict[str, Any],
    ) -> bool:
        """Confirm only an exact reschedule match in the TMS response."""
        if not isinstance(remote, dict):
            return False
        if action_type in ("reschedule", "reattempt"):
            next_attempt = remote.get("next_attempt")
            if not isinstance(next_attempt, dict):
                return False
            remote_date = next_attempt.get("date")
            remote_slot = next_attempt.get("slot")
            return (
                str(remote_date) == str(payload.get("date"))
                and str(remote_slot).lower()
                == str(payload.get("slot")).lower()
            )
        # Other action types need documented response schemas
        # before automatic reconciliation can confirm them.
        return False

    @staticmethod
    def _redact(action_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Strip anything that shouldn't live in the audit ledger."""
        redacted = dict(payload)
        for sensitive in ("phone", "email", "api_key", "token", "password", "card"):
            for key in list(redacted.keys()):
                if sensitive in key.lower():
                    redacted[key] = "[REDACTED]"
        return redacted

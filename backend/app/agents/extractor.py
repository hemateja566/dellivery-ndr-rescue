"""LLM extraction adapter.

Gemini structured output is used ONLY to propose candidate fields. The model
never calls the TMS, never mutates state, and the customer must confirm before
anything is written. If Gemini is unavailable or misbehaves, a deterministic
rule-based fallback keeps the flow moving.

Key fields are validated by `services.validation` before any action is taken.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Optional, Dict, Any

from app.schemas import OutcomeProposal
from app.services.validation import parse_customer_date

logger = logging.getLogger("dellivery.extractor")


class ExtractionResult:
    def __init__(self, proposal: OutcomeProposal, raw: Optional[str] = None):
        self.proposal = proposal
        self.raw = raw


class Extractor:
    def __init__(self, gemini_api_key: Optional[str] = None, model: Optional[str] = None):
        self.gemini_api_key = gemini_api_key
        self.model = model or "gemini-2.0-flash"
        self._model = None  # lazily initialised

    def _get_model(self):
        if self._model is not None:
            return self._model
        if not self.gemini_api_key:
            return None
        try:
            import google.generativeai as genai
            genai.configure(api_key=self.gemini_api_key)
            self._model = genai.GenerativeModel(self.model)
            return self._model
        except Exception as exc:
            logger.warning("Gemini unavailable, using rule-based fallback: %s", exc)
            self._model = False  # sentinel: tried and failed
            return None

    def extract(
        self,
        *,
        message: str,
        history: str = "",
        language: Optional[str] = None,
        ndr_reason: Optional[str] = None,
    ) -> ExtractionResult:
        """Return a structured proposal from masked context."""
        model = self._get_model()
        if model is None:
            return self._rule_based_extract(message, language, ndr_reason)

        try:
            prompt = _build_prompt(message, history, language, ndr_reason)
            # Request JSON-mode / structured output.
            response = model.generate_content(
                prompt,
                generation_config={"response_mime_type": "application/json"},
            )
            text = getattr(response, "text", "") or ""
            proposal = _parse_json_to_proposal(text)
            return ExtractionResult(proposal=proposal, raw=text)
        except Exception as exc:
            logger.exception("LLM extraction failed: %s", exc)
            return self._rule_based_extract(message, language, ndr_reason)

    # ------------------------------------------------------------------
    # Rule-based fallback (deterministic, no LLM)
    # ------------------------------------------------------------------
    def _rule_based_extract(
        self,
        message: str,
        language: Optional[str],
        ndr_reason: Optional[str],
    ) -> ExtractionResult:
        """Deterministic fallback when the LLM is unavailable.

        Extracts date, slot, pincode, address and landmark from free text using
        the same validation helpers used elsewhere, and sets ambiguity based on
        how much usable information was found — so the orchestrator can collect
        missing details instead of escalating everything as "high ambiguity".
        """
        lowered = message.lower().strip()
        candidate_date: Optional[str] = None
        candidate_slot: Optional[str] = None
        pincode: Optional[str] = None
        address: Optional[str] = None
        landmark: Optional[str] = None

        # Date detection (relative + explicit YYYY-MM-DD).
        parsed_date = parse_customer_date(lowered)
        if parsed_date is not None:
            candidate_date = parsed_date.isoformat()

        # Slot detection (English + Hinglish/Hindi).
        for slot in ("morning", "afternoon", "evening", "subah", "shaam", "dopahar"):
            if slot in lowered:
                candidate_slot = slot
                break
        # Map Hindi/Hinglish slot words to English canonical values.
        SLOT_MAP = {"subah": "morning", "shaam": "evening", "dopahar": "afternoon"}
        if candidate_slot in SLOT_MAP:
            candidate_slot = SLOT_MAP[candidate_slot]
        if candidate_slot is None:
            slot_match = re.search(r"\b(\d{1,2}:\d{2})\b", lowered)
            if slot_match:
                candidate_slot = slot_match.group(1)

        # Pincode detection (6 digits).
        pincode_match = re.search(r"\b(\d{6})\b", lowered)
        if pincode_match:
            pincode = pincode_match.group(1)

        # Landmark detection: capture text following a "landmark"/"near"/"ke paas" cue.
        landmark_match = re.search(r"(?:landmark|near|ke paas)\s+([^,\.]+)", lowered)
        if landmark_match:
            landmark = landmark_match.group(1).strip()

        # Address / landmark cue words.
        has_address_cue = any(w in lowered for w in ("address", "pincode", "pin", "landmark", "house", "street", "near"))
        # Capture everything after an address cue as a rough address candidate.
        if has_address_cue:
            address = message  # coarse; the LLM/refined pass can tighten this

        # Delivery context: is the customer talking about their delivery at all?
        # "today" is intentionally excluded — it's too generic (e.g. "cricket
        # score today" is off-topic, not a delivery request).
        delivery_context = any(w in lowered for w in (
            "deliver", "delivery", "order", "courier", "shipment", "awb",
            "package", "parcel", "address", "pincode", "pin", "slot",
            "tomorrow", "kal", "parso", "parson", "evening", "morning", "afternoon",
            "subah", "shaam", "dopahar",
            "cash", "pay", "online", "upi", "prepaid", "refund", "cancel",
            "return", "refuse", "stop", "not ordered", "reach",
        ))

        # Intent classification.
        intent = "clarify"
        # STOP is defensive (safety already handles it).
        if lowered in {"stop", "stopp"}:
            intent = "stop"
        # Prepaid / COD not ready: customer wants to pay online.
        elif any(w in lowered for w in ("pay", "online", "upi", "prepaid", "cash", "cashless")):
            intent = "prepaid"
        # Refusal / RTO cues.
        elif any(w in lowered for w in ("refuse", "cancel", "don't want", "do not want", "not ordered")):
            intent = "refusal" if ("refuse" in lowered or "cancel" in lowered) else "escalate"
        # Address correction cues.
        elif has_address_cue or pincode is not None or landmark is not None:
            intent = "address_update"
        # Date/slot cues — only count as reschedule if there's delivery context
        # (so "cricket score today" isn't misclassified as a reschedule request).
        elif any(w in lowered for w in ("tomorrow", "kal", "parso", "parson", "today", "evening", "morning", "afternoon", "subah", "shaam", "dopahar")):
            if delivery_context:
                intent = "reschedule"
            else:
                intent = "escalate"  # off-topic with a date word → escalate/redirect

        # Ambiguity: lower when we actually extracted usable fields.
        extracted_fields = sum(1 for f in (candidate_date, candidate_slot, pincode, address, landmark) if f)
        if intent in {"stop", "escalate", "refusal"}:
            ambiguity = "low"
        elif extracted_fields >= 3:
            ambiguity = "low"
        elif extracted_fields >= 1:
            ambiguity = "medium"
        else:
            ambiguity = "high"

        missing_fields: list[str] = []
        if intent == "reschedule":
            if not candidate_date:
                missing_fields.append("date")
            if not candidate_slot:
                missing_fields.append("slot")
        if intent == "address_update":
            if not address:
                missing_fields.append("address")
            if not pincode:
                missing_fields.append("pincode")
            if not landmark:
                missing_fields.append("landmark")
        if intent == "refusal":
            missing_fields.append("confirmation")

        proposal = OutcomeProposal(
            intent=intent,
            new_date=candidate_date,
            time_slot=candidate_slot,
            address=address,
            pincode=pincode,
            landmark=landmark,
            language=language or "english",
            ambiguity=ambiguity,
            missing_fields=missing_fields,
        )
        return ExtractionResult(proposal=proposal, raw="rule_based_fallback")


def _build_prompt(message: str, history: str, language: Optional[str], ndr_reason: Optional[str]) -> str:
    from app.agents.prompts import EXTRACTION_SYSTEM_PROMPT
    return EXTRACTION_SYSTEM_PROMPT.format(
        history=history or "(none yet)",
        message=message,
        language=language or "unknown",
        ndr_reason=ndr_reason or "unknown",
    )


def _parse_json_to_proposal(text: str) -> OutcomeProposal:
    """Parse model output into an OutcomeProposal, tolerating minor noise."""
    # Strip markdown fences if present.
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        # Last resort: grab the first {...} block.
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            return OutcomeProposal(intent="clarify", ambiguity="high")
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return OutcomeProposal(intent="clarify", ambiguity="high")

    return OutcomeProposal(
        outcome=data.get("outcome"),
        new_date=data.get("candidate_date"),
        time_slot=data.get("candidate_slot"),
        address=data.get("address"),
        pincode=data.get("pincode"),
        landmark=data.get("landmark"),
        customer_confirmed=bool(data.get("customer_confirmed", False)),
        validation_status=data.get("validation_status", "pending"),
        missing_fields=list(data.get("missing_fields", []) or []),
        intent=data.get("intent", "clarify"),
        language=data.get("language"),
        ambiguity=data.get("ambiguity", "medium"),
    )

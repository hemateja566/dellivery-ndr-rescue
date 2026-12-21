"""Prompts for the LLM extraction adapter.

The LLM's ONLY job is to return a strict JSON extraction: intent, candidate
date, candidate slot, address, pincode, landmark, language, ambiguity and
missing fields. It never calls the TMS, never mutates state, and never talks
directly to the customer — deterministic code handles all of that.

We keep the prompt minimal and give the model only masked context.
"""
from __future__ import annotations

EXTRACTION_SYSTEM_PROMPT = """You are an extraction assistant for a delivery-rescue chat.

TASK: Read the customer's message and the conversation history, then return a
STRICT JSON object with these fields only:
- intent: one of [reschedule, address_update, landmark, prepaid, refusal, rto_confirmed, escalate, clarify, stop, other]
- candidate_date: "YYYY-MM-DD" or null
- candidate_slot: "morning" | "afternoon" | "evening" | "<explicit time>" or null
- address: corrected address string or null
- pincode: 6-digit string or null
- landmark: string or null
- language: the customer's language (english | hindi | hinglish | tamil | other)
- ambiguity: "low" | "medium" | "high"
- missing_fields: list of fields still needed (e.g. ["date", "slot", "pincode"])
- confidence: 0.0 to 1.0

RULES:
1. Output ONLY valid JSON — no markdown fences, no explanation.
2. Never invent a date, slot, address or pincode the customer did not give.
3. If the customer says STOP / opt out, set intent to "stop".
4. If the message is abusive or off-topic, set intent to "escalate".
5. If the customer asks for a refund, discount or compensation, still return
   JSON (safety code handles the reply separately).
6. Resolve relative dates like "tomorrow", "kal", "evening" into a date when
   possible, otherwise leave candidate_date null and list it in missing_fields.
7. Do not ask the model to call any tool or mutate anything.

CONVERSATION HISTORY (masked):
{history}

CUSTOMER MESSAGE (masked):
{message}

DETECTED LANGUAGE SO FAR: {language}
NDR REASON: {ndr_reason}

Return the JSON object now.
"""


# Reason-specific opening messages (deterministic — no LLM needed).
OPENING_MESSAGES = {
    "customer_unreachable": (
        "Hello! We tried to deliver your order but couldn't reach you. "
        "Are you available to receive it? Please tell me a preferred delivery "
        "date and time (morning / afternoon / evening)."
    ),
    "wrong_address": (
        "Hello! The delivery address we have seems incomplete or incorrect. "
        "Could you share the corrected address, a 6-digit pincode and a "
        "landmark so we can deliver successfully?"
    ),
    "customer_says_not_ordered": (
        "Hello! You mentioned you didn't place this order. No problem — "
        "could you clarify so I can help? I can escalate this to a human if "
        "you'd prefer."
    ),
    "customer_refused": (
        "Hello! It looks like you refused the delivery. Do you still want "
        "this order, or should we cancel it and mark it as returned?"
    ),
    "other": (
        "Hello! I'm here to help resolve your delivery issue. Could you tell "
        "me what happened so I can assist?"
    ),
}


def opening_message_for_reason(ndr_reason: str) -> str:
    return OPENING_MESSAGES.get(ndr_reason, OPENING_MESSAGES["other"])

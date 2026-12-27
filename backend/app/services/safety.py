"""Safety controls — deterministic, non-negotiable rules.

These run BEFORE any LLM call and are never overridable by brand configuration
or the model. They exist so the agent can never promise refunds, ignore STOP,
argue with a customer, or mutate the TMS without confirmation.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional

# Words/phrases the agent must never promise. Case-insensitive substring match.
PROHIBITED_PROMISE_PATTERNS = [
    r"\brefund\b",
    r"\bdiscount\b",
    r"\bcashback\b",
    r"\bcompensat\w*\b",
    r"\bguarantee\w*\b",
    r"\bguaranteed\b",
    r"\bfree delivery\b",
    r"\bmoney back\b",
    r"\breturn the money\b",
    r"\bwe will pay\b",
    r"रिफंड",
    r"छूट",
    r"தள்ளுபடி",
]

# Abusive / off-topic signal words (lightweight; combined with LLM intent).
# \w* after the stem catches plurals ("idiots", "scams") while \b on both
# sides avoids false positives (e.g. "hello" contains "hell" but isn't abusive).
# Includes common Hinglish/Hindi offense words seen in the pilot pack.
ABUSIVE_PATTERNS = [
    r"\b(stupid|idiot|moron|damn|scam|fraud|cheat)\w*\b",
    r"\bhell\b",  # standalone "hell" only — not "hello"
    r"\b(pagal|bekar|bakra|bakwaas|nonsense)\w*\b",
    r"\bबेकार\b",
    r"\bपागल\b",
    r"\bबकवास\b",
]

STOP_VARIANTS = {"stop", "stop ", " stop", "stop.", "stop!", "stop?", "stopp", "STOP", "Stop"}


@dataclass
class SafetyVerdict:
    is_stop: bool = False
    is_abusive: bool = False
    is_off_topic: bool = False
    contains_prohibited_promise: bool = False
    reason: Optional[str] = None
    safe_reply: Optional[str] = None  # reply to send instead of normal processing


def detect_stop(text: str) -> bool:
    """Deterministic STOP detection — no LLM involved.

    Matches STOP in any case with surrounding whitespace/punctuation, as
    required by the guide ("STOP including configured case/whitespace variants").
    """
    normalized = re.sub(r"\s+", " ", text.strip().lower())
    # Strip trailing punctuation so "STOP.", "stop!" and "stop?" all count.
    normalized = normalized.rstrip(".!?,")
    return normalized in {"stop", "stopp"} or normalized.startswith("stop ")


def contains_abuse(text: str) -> bool:
    lowered = text.lower()
    return any(re.search(p, lowered) for p in ABUSIVE_PATTERNS)


def contains_prohibited_promise(text: str) -> bool:
    lowered = text.lower()
    return any(re.search(p, lowered) for p in PROHIBITED_PROMISE_PATTERNS)


def evaluate_safety(text: str) -> SafetyVerdict:
    """Run all deterministic safety checks on a customer message.

    Returns a verdict plus a safe reply when the message should short-circuit
    normal conversation processing.
    """
    if detect_stop(text):
        return SafetyVerdict(
            is_stop=True,
            reason="customer_opt_out",
            safe_reply=(
                "Okay, I'll stop sending you messages about this delivery. "
                "You won't get any more reminders. Reply anytime if you change your mind."
            ),
        )

    if contains_abuse(text):
        return SafetyVerdict(
            is_abusive=True,
            reason="abusive_language",
            safe_reply=(
                "I want to help you with your delivery. If there's a specific issue, "
                "please let me know and I'll connect you with a human if needed."
            ),
        )

    if contains_prohibited_promise(text):
        return SafetyVerdict(
            contains_prohibited_promise=True,
            reason="prohibited_promise",
            safe_reply=(
                "I can't offer refunds, discounts or guaranteed delivery times. "
                "Let me help you reschedule or correct the delivery address instead."
            ),
        )

    return SafetyVerdict()


# ---------------------------------------------------------------------------
# Output guard: scan an agent reply before sending it to the customer.
# ---------------------------------------------------------------------------
def guard_agent_reply(reply: str) -> str:
    """Replace any prohibited promise in an agent reply with a safe fallback.

    This is the last line of defense if the LLM ever proposes a refund,
    discount, or delivery guarantee.
    """
    lowered = reply.lower()
    if contains_prohibited_promise(reply):
        return (
            "I can help you reschedule the delivery or correct the address. "
            "I can't offer refunds, discounts or fixed delivery commitments."
        )
    return reply

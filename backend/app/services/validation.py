"""Validation service — deterministic checks before any TMS mutation.

Rules (no LLM needed), aligned to the Dellivery client brief and kickoff
transcript:
  * pincode: exactly 6 digits. The TMS rejects pincodes it doesn't serve, so
    we validate format locally and call the TMS pincode endpoint before
    writing an address correction.
  * date: parse relative expressions ("tomorrow", "kal", "parson", "today")
          into YYYY-MM-DD. Re-attempts allowed today to 3 days ahead, NO
          Sundays (client brief constraint).
  * slot: morning / afternoon / evening
  * landmark: non-empty string when required
  * shipment eligibility: brand config allows the action
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Optional, Tuple

PINCODE_PATTERN = re.compile(r"^\d{6}$")

ALLOWED_SLOTS = {"morning", "afternoon", "evening"}
# Client brief: "Re-attempts: today to 3 days ahead, no Sundays."
MIN_DELIVERY_DAYS = 0      # today allowed
MAX_DELIVERY_DAYS = 3      # up to 3 days ahead

# Hindi / Hinglish relative day words mapped to day offsets from today.
RELATIVE_DAYS = {
    "today": 0, "aj": 0, "aaj": 0,
    "tomorrow": 1, "kal": 1,
    "day after tomorrow": 2, "parson": 2, "parso": 2,
}


class ValidationError(Exception):
    pass


def validate_pincode(pincode: Optional[str]) -> Tuple[bool, Optional[str]]:
    """Return (is_valid, normalized_pincode_or_none).

    Exactly 6 digits. A 5-digit pincode (e.g. "41102" when the customer
    meant "411021") is rejected — the customer must correct it.
    """
    if not pincode:
        return False, None
    digits = re.sub(r"\D", "", pincode)
    if PINCODE_PATTERN.match(digits):
        return True, digits
    return False, None


def parse_customer_date(text: str) -> Optional[date]:
    """Parse a date from free text. Returns None if no usable date found."""
    lowered = text.lower().strip()
    # Sort by key length descending so longer phrases like "day after tomorrow"
    # are checked before shorter substrings like "tomorrow".
    for word, offset in sorted(RELATIVE_DAYS.items(), key=lambda kv: len(kv[0]), reverse=True):
        if word in lowered:
            return date.today() + timedelta(days=offset)
    # Try explicit YYYY-MM-DD.
    match = re.search(r"(\d{4})-(\d{2})-(\d{2})", lowered)
    if match:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return None
    return None


def is_sunday(d: date) -> bool:
    return d.weekday() == 6  # Monday=0 ... Sunday=6


def validate_delivery_date(candidate_date: Optional[date]) -> Tuple[bool, Optional[date], Optional[str]]:
    """Check the date is within the client's delivery window.

    Window: today to 3 days ahead, excluding Sundays.
    """
    if candidate_date is None:
        return False, None, "no_date_provided"
    today = date.today()
    if candidate_date < today:
        return False, candidate_date, "date_in_past"
    delta = (candidate_date - today).days
    if delta < MIN_DELIVERY_DAYS:
        return False, candidate_date, "date_too_soon"
    if delta > MAX_DELIVERY_DAYS:
        return False, candidate_date, "date_too_far"
    if is_sunday(candidate_date):
        return False, candidate_date, "date_is_sunday"
    return True, candidate_date, None


def delivery_date_from_offset(day_offset: Optional[int]) -> Tuple[bool, Optional[date], Optional[str]]:
    """Convert a day offset (0=today, 1=tomorrow, 2=day after tomorrow) into
    a valid delivery date, skipping Sundays."""
    if day_offset is None:
        return False, None, "no_date_provided"
    candidate = date.today() + timedelta(days=day_offset)
    return validate_delivery_date(candidate)


def validate_slot(slot: Optional[str]) -> Tuple[bool, Optional[str]]:
    if not slot:
        return False, None
    slot = slot.strip().lower()
    if slot in ALLOWED_SLOTS:
        return True, slot
    # Accept explicit time like "10:00" → treat as explicit slot.
    if re.match(r"^\d{1,2}:\d{2}$", slot):
        return True, slot
    return False, None


def validate_landmark(landmark: Optional[str]) -> Tuple[bool, Optional[str]]:
    if not landmark or not landmark.strip():
        return False, None
    return True, landmark.strip()


def validate_action_allowed(brand_allowed_actions: Optional[list], action_type: str) -> bool:
    """Check whether a brand allows a given rescue action."""
    if not brand_allowed_actions:
        # No brand config → allow the core rescue actions by default.
        return action_type in {"reschedule", "address_update", "prepaid", "refusal", "rto_confirmed"}
    return action_type in brand_allowed_actions

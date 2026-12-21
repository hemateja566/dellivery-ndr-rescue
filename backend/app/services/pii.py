"""PII masking.

Mask phones, emails and other identifiers BEFORE text reaches LLM prompts or
logs. Conservative masking: we minimise the data sent to the model and never
assume regex catches every name or house number.

Original (unmasked) data is kept only in access-controlled storage; the TMS
integration layer is the only place that touches unmasked fields when required.
"""
from __future__ import annotations

import re

# Indian mobile numbers: 10 digits, often with +91 / 91 prefix.
# Allows optional spaces/dashes between digit groups (e.g. "+91 98765 43210").
PHONE_PATTERN = re.compile(
    r"(\+?91[\s-]?)?[6-9](?:[\s-]?\d){9}"
)
EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
AADHAAR_PATTERN = re.compile(r"\b\d{4}\s?\d{4}\s?\d{4}\b")
PAN_PATTERN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")


def mask_phone(text: str) -> str:
    return PHONE_PATTERN.sub("[PHONE]", text)


def mask_email(text: str) -> str:
    return EMAIL_PATTERN.sub("[EMAIL]", text)


def mask_ids(text: str) -> str:
    text = AADHAAR_PATTERN.sub("[ID]", text)
    text = PAN_PATTERN.sub("[ID]", text)
    return text


def mask_pii(text: str) -> str:
    """Apply all conservative masks in a fixed order."""
    text = mask_phone(text)
    text = mask_email(text)
    text = mask_ids(text)
    return text


def mask_shipment_for_display(shipment: dict) -> dict:
    """Return a copy of a shipment dict with PII masked for UI/logs."""
    masked = dict(shipment)
    for key in ("customer_phone", "customer_email", "address"):
        if key in masked and masked[key]:
            masked[key] = mask_pii(str(masked[key]))
    return masked

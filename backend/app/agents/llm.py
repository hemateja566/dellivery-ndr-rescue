"""Optional Gemini fallback for messages the rules cannot read.

It only classifies. It never sees addresses: callers skip it for anything that
looks like one, and digits are removed from what is sent.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Optional

import httpx

from app.config import settings
from app.services.pii import mask_pii

logger = logging.getLogger("dellivery.llm")

PROMPT = """Classify a delivery customer's message (English, Hindi, Hinglish or Tamil).
Return JSON only: {{"intent": "reschedule|prepaid|rto|yes|no|offtopic|unknown",
"day_offset": 0-7 or null, "slot": "morning|afternoon|evening" or null}}
Message: {message}"""


def redact_for_llm(text: str) -> str:
    return re.sub(r"\d{3,}", "[NUMBER]", mask_pii(text))


def classify(message: str) -> Optional[dict]:
    if not settings.gemini_api_key:
        return None
    try:
        response = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent",
            headers={"x-goog-api-key": settings.gemini_api_key},
            json={
                "contents": [{"parts": [{"text": PROMPT.format(message=redact_for_llm(message))}]}],
                "generationConfig": {"responseMimeType": "application/json"},
            },
            timeout=8,
        )
        response.raise_for_status()
        data = json.loads(response.json()["candidates"][0]["content"]["parts"][0]["text"])
        return data if isinstance(data, dict) else None
    except Exception as exc:  # never let the model take the flow down
        logger.warning("LLM fallback failed: %s", type(exc).__name__)
        return None

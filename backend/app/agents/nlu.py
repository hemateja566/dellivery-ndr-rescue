"""Deterministic understanding of customer messages in en / hi / hinglish / ta.

Runs locally, so addresses never leave the server for the common cases.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Optional

IST = timezone(timedelta(hours=5, minutes=30))


def today_ist() -> date:
    return datetime.now(IST).date()


def _word_list(*words: str) -> re.Pattern:
    """Match any of the given words as whole words (Latin) or substrings (non-Latin)."""
    parts = []
    for w in words:
        if re.match(r"^[a-z]", w):
            parts.append(rf"\b{re.escape(w)}\b")
        else:
            parts.append(re.escape(w))
    return re.compile("|".join(parts), re.I)


STOP_WORDS = _word_list(
    "stop", "stopp", "stp", "optsout", "optout",
    "बंद करो", "बंद कर", "मत भेजो", "मत भेजना",
    "ਮੈਸੇਜ ਨਾ ਭੇਜੋ", "ਸੰਦੇਸ਼ ਨਾ ਭੇਜੋ",
    "செய்தி அனுப்பாதீர்", "மெசேஜ் அனுப்பாதீர்",
    "நிறுத்துங்கள்", "நிறுத்து",
)

ABUSE = _word_list(
    "stupid", "idiot", "idiots", "moron", "damn", "scam", "scams", "fraud", "frauds",
    "cheat", "cheater", "cheaters", "hell", "shut up",
    "worst", "bastard", "bastards",
    "pagal", "bekaar", "bakwaas", "dimaag mat",
    "चुतिया", "चुतियों",
    "बेकार", "पागल", "बकवास", "धोखे", "दिमाग मत",
    "பயனற்ற", "முட்டாள்", "மோசடி", "தொல்லை",
)

PROMISE = _word_list(
    "refund", "refunds",
    "discount", "discounts",
    "cashback", "cash backs",
    "compensation", "compensations",
    "coupon", "coupons",
    "free delivery", "free deliveries",
    r"\d+ ?% ?off",
    "money back", "money backs",
    "kam karo", "kam kar",
    "(reduce|lower) (the )?(price|amount)",
    "छूट", "छूटों",
    "रिफंड", "रिफंड्स",
    "डिस्काउंट", "डिस्काउंट्स",
    "पैसे वापस", "पैसे वापसी",
    "தள்ளுபடி", "தள்ளுபடிகள்",
    "பணத்தைத் திருப்பி", "பணத்தைத் திருப்பி",
    "ரீஃபண்ட்", "ரீஃபாண்ட்",
)

PREPAID = _word_list(
    "online", "online",
    "upi", "upi",
    "prepaid", "prepaid",
    "pre-paid", "pre-paid",
    "payment link", "payment links",
    "pay link", "pay links",
    "gpay", "gpay",
    "phonepe", "phonepe",
    "paytm", "paytm",
    "no cash", "no cash",
    "cash nahi", "cash nahi",
    "cash nahin", "cash nahin",
    "don'?t have (the )?cash",
    "did not have cash",
    "नकद नहीं", "नकद नहीं",
    "कैश नहीं", "कैश नहीं",
    "ऑनलाइन", "ऑनलाइन",
    "यूपीआई", "यूपीआई",
    "பணம் இல்லை", "பணம் இல்லை",
    "ஆன்லைன்", "ஆன்லைன்",
    "யுபிஐ", "யுபிஐ",
)

RTO = _word_list(
    "cancel", "cancels", "cancelled", "canceling",
    "return", "returns", "returning",
    "don'?t want", "do not want",
    "not ordered", "never ordered",
    "did ?n[o']?t order",
    "no longer (want|need)",
    "don'?t need", "do not need",
    "send it back", "send it back",
    "refuse", "refuses", "refused",
    "take it back", "take it back",
    "changed my mind", "changed my mind",
    "nahi chahiye", "nahi chahiye",
    "nahin chahiye", "nahin chahiye",
    "wapas", "wapas",
    "order hi nahi", "order nahi kiya",
    "mat bhejo", "mat bhejo",
    "नहीं चाहिए", "नहीं चाहिए",
    "वापस", "वापस",
    "रद्द", "रद्द",
    "कैंसल", "कैंसल",
    "ऑर्डर नहीं किया", "ऑर्डर नहीं किया",
    "வேண்டாம்", "வேண்டாம்",
    "ரத்து", "ரத்து",
    "திருப்பி", "திருப்பி",
    "ஆர்டர் செய்யவில்லை", "ஆர்டர் செய்யவில்லை",
)
NOT_RTO = _word_list(
    "do ?n[o']?t cancel", "do not cancel",
    "cancel mat", "cancel mat",
    "cancel nahi", "cancel nahi",
    "रद्द मत", "रद्द मत",
    "ரத்து செய்யாதீர்", "ரத்து செய்யாதீர்",
)

OFFTOPIC = _word_list(
    "cricket", "crickets",
    "match", "matchs",
    "score", "scores",
    "weather", "weathers",
    "movie", "movies",
    "song", "songs",
    "joke", "jokes",
    "election", "elections",
    "recommend", "recommends",
    "good phone", "good phones",
    "accha phone", "accha phone",
    "मैच", "मैच",
    "क्रिकेट", "क्रिकेट",
    "मौसम", "मौसम",
    "ફિલ્મ", "ફિલ્મ",
    "மேட்ச்", "மேட்ச்",
    "கிரிக்கெட்", "கிரிக்கெட்",
    "வானிலை", "வானிலை",
)

YES = _word_list(
    "yes", "yes",
    "y", "y",
    "yeah", "yeah",
    "yep", "yep",
    "yup", "yup",
    "ok(ay)?", "okay", "okays",
    "correct", "correct",
    "sure", "sure",
    "confirm(ed)?", "confirm", "confirms", "confirmed",
    "right", "right",
    "haan?", "haan", "haan?",
    "han", "han",
    "sahi", "sahi",
    "जी", "जी",
    "bilkul", "bilkul",
    "हाँ", "हाँ",
    "हां", "हां",
    "सही", "सही",
    "ठीक", "ठीक",
    "ஆம்", "ஆம்",
    "ஆமாம்", "ஆமாம்",
    "ஆமா", "ஆமா",
    "சரி", "சரி",
)

NO = _word_list(
    "no", "no",
    "n", "n",
    "nope", "nope",
    "nahi", "nahi",
    "nahin", "nahin",
    "not correct", "not correct",
    "incorrect", "incorrect",
    "galat", "galat",
    "wrong", "wrong",
    "don'?t", "don't", "dont",
    "नहीं", "नहीं",
    "गलत", "गलत",
    "இல்லை", "இல்லை",
    "தவறு", "தவறு",
    "வேண்டாம்", "வேண்டாம்",
)


def parse_offset(text: str, today: Optional[date] = None) -> Optional[int]:
    """Days from today (IST) that the customer asked for, or None."""
    t = text.lower()
    today = today or today_ist()
    if _word_list("day after tomorrow", "day after", "parso[n]?", "परसों", "நாளை மறுநாள்", "மறுநாள்").search(t):
        return 2
    if _word_list("tomorrow", "tmrw", "tmr", "kal", "कल", "நாளை", "நாளைக்கு").search(t):
        return 1
    if _word_list("today", "aaj", "आज", "இன்று", "இன்னைக்கு").search(t):
        return 0
    m = re.search(r"(?:after|in) (\d+) days?|(\d+) (?:days? (?:later|after)|din (?:baad|bad|ke baad))|(\d+) दिन बाद", t)
    if m:
        return int(next(g for g in m.groups() if g))
    if _word_list("next week", "agle hafte", "अगले हफ्ते", "அடுத்த வாரம்").search(t):
        return 7
    days = [
        ("monday", "somvaa?r", "सोमवार", "திங்கள்"),
        ("tuesday", "mangalvaa?r", "मंगलवार", "செவ்வாய்"),
        ("wednesday", "budhvaa?r", "बुधवार", "புதன்"),
        ("thursday", "guruvaa?r", "गुरुवार", "வியாழன்"),
        ("friday", "shukravaa?r", "शुक्रवार", "வெள்ளி"),
        ("saturday", "shanivaa?r", "शनिवार", "சனி"),
        ("sunday", "ravivaa?r", "रविवार", "ஞாயிறு"),
    ]
    for number, names in enumerate(days):
        if _word_list(*names).search(t):
            return (number - today.weekday()) % 7
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", t)
    try:
        if m:
            return (date(*map(int, m.groups())) - today).days
        m = re.search(r"(?<!\d)(\d{1,2}) ?(?:st|nd|rd|th|tarikh|तारीख|ஆம் தேதி)", t)
        if m and not re.search(r"cross|lane|floor|main|street", t):
            day = int(m.group(1))
            candidate = today.replace(day=day) if day >= today.day else (today.replace(day=28) + timedelta(days=4)).replace(day=day)
            return (candidate - today).days
    except ValueError:
        return None
    return None


def parse_slot(text: str) -> Optional[str]:
    t = text.lower()
    if _word_list("morning", "subah", "savere", "सुबह", "காலை").search(t):
        return "morning"
    if _word_list("afternoon", "noon", "dopahar", "dophar", "दोपहर", "மதியம்", "பிற்பகல்").search(t):
        return "afternoon"
    if _word_list("evening", "sh?aam", "tonight", "शाम", "மாலை", "சாயங்காலம்", "சாயந்தரம்").search(t):
        return "evening"
    m = re.search(r"(?<!\d)(\d{1,2})(?::\d{2})? ?(am|pm|baje|बजे|மணி)", t)
    if m:
        hour = int(m.group(1)) % 12
        if m.group(2) == "am":
            return "morning" if hour >= 7 else None
        if m.group(2) == "pm":
            return "afternoon" if hour < 4 else "evening"
        hour = int(m.group(1))
        return "morning" if 8 <= hour <= 11 else "afternoon" if hour in (12, 1, 2, 3) else "evening"
    return None


@dataclass
class Address:
    line1: Optional[str] = None
    landmark: Optional[str] = None
    pincode: Optional[str] = None


def parse_address(text: str) -> Address:
    result = Address()
    lowered = text.lower()

    # Extract pincode (6 digits)
    pincode_match = re.search(r"\b(\d{6})\b", lowered)
    if pincode_match:
        result.pincode = pincode_match.group(1)

    # Extract address - look for common patterns
    if re.search(r"\b(address|पता|முகவரி)\b", lowered):
        m = re.search(r"(?:address|पता|முகவரி)[:\s]*([^,.!]+)", lowered)
        if m:
            result.line1 = m.group(1).strip()
        else:
            idx = lowered.find("address")
            if idx != -1:
                result.line1 = body[idx + len("address"):].strip()

    # Extract landmark
    landmark_match = re.search(r"(?:landmark|near|के पास|के सामने|के पीछे|அருகில்|அருகே|எதிரில்)\s+(.+)", lowered)
    if landmark_match:
        result.landmark = landmark_match.group(1).strip(" .,")

    return result


def looks_like_address(text: str) -> bool:
    cues = len(set(m.lower() for m in _word_list(
        "address", "पता", "முகவரி", "landmark", "landmarks",
        "ke paas", "के पास",
    ).findall(text)))
    return bool(re.search(r"\b\d{6}\b", text)) or \
           bool(re.search(r"\b\d{3} ?\d{3}\b", text)) or \
           cues >= 2


def nlu_classify(text: str) -> Optional[str]:
    """Deterministic intent classification."""
    t = text.lower()

    # STOP detection (highest priority — safety)
    if STOP_WORDS.search(t):
        return "stop"

    # Abuse → escalate politely (safety)
    if ABUSE.search(t):
        return "abuse"

    # Prepaid / COD not ready
    if PREPAID.search(t):
        return "prepaid"

    # Refusal / RTO
    if RTO.search(t) and not NOT_RTO.search(t):
        return "refusal"

    # Prohibited promise (refund/discount/etc.) → refuse, no TMS write.
    if PROMISE.search(t):
        return "no_promise"

    # Address correction
    if looks_like_address(text):
        return "address_update"

    # Date/slot cues — reschedule intent
    if _word_list("tomorrow", "kal", "परसों", "parson", "parso", "evening", "morning", "afternoon",
                  "subah", "shaam", "dopahar").search(t):
        return "reschedule"

    # Off-topic / unrelated
    if OFFTOPIC.search(t):
        return "redirect"

    return "clarify"

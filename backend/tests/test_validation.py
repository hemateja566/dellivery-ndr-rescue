"""Unit tests for deterministic validation rules."""
from datetime import date, timedelta

from app.services.validation import (
    validate_pincode, parse_customer_date, validate_delivery_date,
    validate_slot, validate_landmark, validate_action_allowed,
)


def test_pincode_validation():
    assert validate_pincode("110001") == (True, "110001")
    assert validate_pincode("400 001") == (True, "400001")   # spaces stripped
    assert validate_pincode("12345") == (False, None)        # 5 digits
    assert validate_pincode("1234567") == (False, None)      # 7 digits
    assert validate_pincode("abcdef") == (False, None)
    assert validate_pincode(None) == (False, None)


def test_relative_date_parsing():
    from datetime import date, timedelta
    assert parse_customer_date("tomorrow") == date.today() + timedelta(days=1)
    assert parse_customer_date("kal") == date.today() + timedelta(days=1)
    assert parse_customer_date("today") == date.today()
    assert parse_customer_date("2026-12-25") is not None
    assert parse_customer_date("maybe next month") is None


def test_date_window():
    today = date.today()
    # Today is allowed per client brief ("today to 3 days ahead").
    ok, d, err = validate_delivery_date(today)
    assert ok is True
    ok, d, err = validate_delivery_date(today + timedelta(days=2))
    assert ok is True
    # 4 days ahead is too far.
    ok, d, err = validate_delivery_date(today + timedelta(days=4))
    assert ok is False
    # Past date is invalid.
    ok, d, err = validate_delivery_date(today - timedelta(days=1))
    assert ok is False
    # None is invalid.
    ok, d, err = validate_delivery_date(None)
    assert ok is False


def test_slot_validation():
    assert validate_slot("morning") == (True, "morning")
    assert validate_slot("Evening") == (True, "evening")
    assert validate_slot("10:00") == (True, "10:00")
    assert validate_slot("midnight") == (False, None)
    assert validate_slot(None) == (False, None)


def test_landmark_validation():
    assert validate_landmark("near the temple") == (True, "near the temple")
    assert validate_landmark("") == (False, None)
    assert validate_landmark(None) == (False, None)


def test_action_allowed():
    assert validate_action_allowed(["reschedule", "address_update"], "reschedule") is True
    assert validate_action_allowed(["reschedule"], "prepaid") is False
    assert validate_action_allowed(None, "refusal") is True   # default allow core actions

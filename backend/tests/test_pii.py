"""Unit tests for PII masking."""
from app.services.pii import mask_pii, mask_phone, mask_email, mask_ids


def test_phone_masking():
    assert "[PHONE]" in mask_pii("Call me at 9876543210")
    assert "[PHONE]" in mask_pii("+91 98765 43210")
    assert "9876543210" not in mask_pii("Call me at 9876543210")


def test_email_masking():
    assert "[EMAIL]" in mask_pii("Email me at a@b.com")
    assert "a@b.com" not in mask_pii("Email me at a@b.com")


def test_id_masking():
    assert "[ID]" in mask_pii("Aadhaar 1234 5678 9012")
    assert "[ID]" in mask_pii("PAN ABCDE1234F")

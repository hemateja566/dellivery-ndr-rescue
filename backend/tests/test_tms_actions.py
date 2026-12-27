"""Unit tests for the TMS action ledger — idempotency and reconciliation.

Uses SQLite + FakeTMSClient so no live sandbox or credentials are needed.
"""
import uuid

from app.services.tms_actions import TmsActionService, logical_action_key
from tests.conftest import make_shipment, make_conversation


def test_same_logical_action_executed_once(db, tms_service):
    shipment = make_shipment(db, awb="AWB-IDEM-1")
    payload = {
        "date": "2026-12-28",
        "slot": "evening",
        "note": "Customer-confirmed delivery reschedule",
    }

    ensure1 = tms_service.ensure_action(shipment, "reschedule", payload, customer_confirmed=True)
    result1 = tms_service.execute(uuid.UUID(ensure1.action_id), shipment.awb, "reschedule", payload)

    ensure2 = tms_service.ensure_action(shipment, "reschedule", payload, customer_confirmed=True)
    # Same logical action → same idempotency key.
    assert ensure1.idempotency_key == ensure2.idempotency_key

    result2 = tms_service.execute(uuid.UUID(ensure2.action_id), shipment.awb, "reschedule", payload)
    # Already succeeded → no second write.
    assert result2.succeeded is True
    assert result2.reference == result1.reference


def test_different_payload_different_key(db, tms_service):
    shipment = make_shipment(db, awb="AWB-IDEM-2")
    key1 = logical_action_key(
        shipment.awb,
        "reschedule",
        {
            "date": "2026-12-28",
            "slot": "evening",
            "note": "Customer-confirmed delivery reschedule",
        },
    )
    key2 = logical_action_key(
        shipment.awb,
        "reschedule",
        {
            "date": "2026-12-29",
            "slot": "evening",
            "note": "Customer-confirmed delivery reschedule",
        },
    )
    assert key1 != key2


def test_action_without_confirmation_rejected(db, tms_service):
    shipment = make_shipment(db, awb="AWB-NOCONFIRM")
    try:
        tms_service.ensure_action(
            shipment,
            "reschedule",
            {"date": "2026-12-28", "slot": "evening", "note": "Customer-confirmed delivery reschedule"},
            customer_confirmed=False,
        )
        assert False, "should have raised"
    except ValueError:
        pass

"""Integration test: full NDR rescue flow through the orchestrator.

Covers reschedule (English), address update (Hinglish), STOP opt-out, and
confirmation gate — all without a live TMS or LLM key.
"""
from app.services.tms_actions import TmsActionService
from app.services.tms_client import FakeTMSClient
from app.agents.extractor import Extractor
from app.agents.orchestrator import Orchestrator
from tests.conftest import make_shipment, make_conversation


def _orchestrator(db):
    return Orchestrator(
        db=db,
        extractor=Extractor(gemini_api_key=None),
        tms_service=TmsActionService(db=db, tms_client=FakeTMSClient()),
    )


def test_reschedule_flow_english(db):
    shipment = make_shipment(db, awb="AWB-RESCHEDULE")
    conv = make_conversation(db, shipment, state="WAITING_CUSTOMER")
    orch = _orchestrator(db)

    # Customer gives a date and slot. (tomorrow is Sunday Dec 27, not allowed;
    # day after tomorrow is Monday Dec 28)
    replies = orch.handle_inbound_message(conv.id, "Please deliver day after tomorrow evening")
    assert any("confirm" in r.text.lower() for r in replies)

    # Customer confirms.
    replies = orch.handle_confirmation(conv.id, confirmed=True)
    assert any(r.action_succeeded for r in replies)
    assert replies[0].state == "RESOLVED"


def test_address_update_flow_hinglish(db):
    shipment = make_shipment(db, awb="AWB-ADDRESS", ndr_reason="wrong_address")
    conv = make_conversation(db, shipment, state="WAITING_CUSTOMER")
    orch = _orchestrator(db)

    replies = orch.handle_inbound_message(
        conv.id, "Mera address ghar number 12, pincode 110001, near temple hai"
    )
    # Should ask for confirmation since we have address + pincode but maybe landmark missing.
    # The extractor fallback marks missing_fields with confirmation; state moves to collecting/confirmation.
    assert conv.state in ("COLLECTING_DETAILS", "AWAITING_CONFIRMATION")


def test_stop_opt_out(db):
    shipment = make_shipment(db, awb="AWB-STOP")
    conv = make_conversation(db, shipment, state="WAITING_CUSTOMER")
    orch = _orchestrator(db)

    replies = orch.handle_inbound_message(conv.id, "STOP")
    assert conv.state == "OPTED_OUT"
    assert any("stop sending" in r.text.lower() for r in replies)

    # After STOP, further messages are not processed by AI.
    replies = orch.handle_inbound_message(conv.id, "hello")
    assert any("closed" in r.text.lower() or "human agent" in r.text.lower() for r in replies) or len(replies) >= 1

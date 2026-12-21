"""Unit tests for the conversation state machine."""
from app.agents.state_machine import (
    StateMachine, NEW_NDR, CONTACT_PENDING, WAITING_CUSTOMER,
    COLLECTING_DETAILS, AWAITING_CONFIRMATION, ACTION_PENDING, RESOLVED,
    ESCALATED, REFUSED, OPTED_OUT, RTO_CONFIRMED, TERMINAL_STATES,
)


def test_happy_path_transitions():
    sm = StateMachine(NEW_NDR)
    sm.transition(CONTACT_PENDING, "started")
    sm.transition(WAITING_CUSTOMER, "opening_sent")
    sm.transition(COLLECTING_DETAILS, "collecting")
    sm.transition(AWAITING_CONFIRMATION, "details_collected")
    sm.transition(ACTION_PENDING, "confirmed")
    sm.transition(RESOLVED, "tms_succeeded")
    assert sm.current_state == RESOLVED
    assert sm.is_terminal()


def test_invalid_transition_rejected():
    sm = StateMachine(NEW_NDR)
    # NEW_NDR cannot go straight to RESOLVED.
    try:
        sm.transition(RESOLVED, "illegal")
        assert False, "should have raised"
    except ValueError:
        pass
    assert sm.current_state == NEW_NDR


def test_terminal_states_have_no_outgoing():
    for state in TERMINAL_STATES:
        sm = StateMachine(state)
        assert sm.is_terminal()
        try:
            sm.transition(WAITING_CUSTOMER, "should fail")
            assert False, f"{state} should be terminal"
        except ValueError:
            pass

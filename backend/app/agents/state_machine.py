"""Conversation state machine.

Allowed transitions (from the build guide):

    NEW_NDR -> CONTACT_PENDING -> WAITING_CUSTOMER
      -> COLLECTING_DETAILS -> AWAITING_CONFIRMATION
      -> ACTION_PENDING -> RESOLVED
      -> (or) ESCALATED / REFUSED / OPTED_OUT / RTO_CONFIRMED

The state machine enforces allowed transitions and confirmation gates; it
rejects impossible or out-of-order actions. Conversation state is kept separate
from shipment/TMS state: a conversation can be RESOLVED while the TMS action is
still pending or uncertain.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, List

# Every state the conversation can be in.
NEW_NDR = "NEW_NDR"
CONTACT_PENDING = "CONTACT_PENDING"
WAITING_CUSTOMER = "WAITING_CUSTOMER"
COLLECTING_DETAILS = "COLLECTING_DETAILS"
AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
ACTION_PENDING = "ACTION_PENDING"
RESOLVED = "RESOLVED"
ESCALATED = "ESCALATED"
REFUSED = "REFUSED"
OPTED_OUT = "OPTED_OUT"
RTO_CONFIRMED = "RTO_CONFIRMED"

TERMINAL_STATES = {RESOLVED, ESCALATED, REFUSED, OPTED_OUT, RTO_CONFIRMED}

# Allowed transitions: current_state -> set of next states.
ALLOWED_TRANSITIONS = {
    NEW_NDR: {CONTACT_PENDING, WAITING_CUSTOMER, ESCALATED},
    CONTACT_PENDING: {WAITING_CUSTOMER, ESCALATED},
    WAITING_CUSTOMER: {COLLECTING_DETAILS, AWAITING_CONFIRMATION, ESCALATED, OPTED_OUT},
    COLLECTING_DETAILS: {AWAITING_CONFIRMATION, WAITING_CUSTOMER, ESCALATED, COLLECTING_DETAILS},
    AWAITING_CONFIRMATION: {ACTION_PENDING, WAITING_CUSTOMER, ESCALATED, REFUSED},
    ACTION_PENDING: {RESOLVED, ESCALATED, RTO_CONFIRMED},
    # Terminal states have no outgoing transitions.
    RESOLVED: set(),
    ESCALATED: set(),
    REFUSED: set(),
    OPTED_OUT: set(),
    RTO_CONFIRMED: set(),
}


@dataclass
class Transition:
    from_state: str
    to_state: str
    reason: str


class StateMachine:
    def __init__(self, current_state: str):
        self.current_state = current_state

    def can_transition(self, to_state: str) -> bool:
        return to_state in ALLOWED_TRANSITIONS.get(self.current_state, set())

    def transition(self, to_state: str, reason: str) -> Transition:
        if not self.can_transition(to_state):
            raise ValueError(
                f"Invalid transition {self.current_state} -> {to_state}: {reason}"
            )
        transition = Transition(self.current_state, to_state, reason)
        self.current_state = to_state
        return transition

    def is_terminal(self) -> bool:
        return self.current_state in TERMINAL_STATES

    def requires_confirmation(self) -> bool:
        return self.current_state == AWAITING_CONFIRMATION

    def is_collecting(self) -> bool:
        return self.current_state in {COLLECTING_DETAILS, WAITING_CUSTOMER}

    def summary(self) -> str:
        return f"{self.current_state}{' (terminal)' if self.is_terminal() else ''}"

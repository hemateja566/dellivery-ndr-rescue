# Dellivery NDR Rescue — Architecture

## Overview

Modular monolith: one FastAPI service, one PostgreSQL database, one React/Vite frontend, one external TMS integration. Easier to deploy and debug than microservices while preserving clear module boundaries.

## Data flow

```
TMS NDR event (polling)
        |
        v
NDR ingestion + shipment upsert
        |
        v
Conversation orchestrator <----> PostgreSQL
        |                         - shipments
        |                         - conversations/messages
        |                         - shipment_events
        |                         - tms_actions/outbox
        v
Customer channel (WhatsApp-style web chat)
        |
        v
PII masking -> deterministic safety -> LLM extraction (Gemini)
        |
        v
Conversation state machine -> validation -> customer confirmation
        |
        v
TMS action service (idempotency + rate limit + retry + reconcile)
        |
        v
TMS write-back + shipment timeline
        |
        v
Ops console (filters, chat, takeover, metrics)
```

## Component responsibilities

| Component | Responsibility |
|-----------|---------------|
| NDR ingestion | Fetch/receive NDRs; normalize reason/status; upsert shipments; handle pagination |
| TMS client | Auth, timeouts, rate limiting, retries/backoff, pagination, API error mapping |
| Conversation orchestrator | Load state, apply safety, call extraction, validate, select next step, persist messages |
| LLM adapter | Classify intent + extract fields into strict Pydantic schema; never calls TMS directly |
| State machine | Enforce allowed transitions + confirmation gates; reject out-of-order actions |
| Validation service | Validate date/time slot, pincode, landmark, allowed brand actions, eligibility |
| TMS action service | Persist action before network call, deduplicate, execute, reconcile uncertain outcomes |
| Timeline service | Append-only audit events for NDR, messages, decisions, approvals, actions, operator events |
| Ops API/UI | Shipment list, filters, conversation detail, takeover, metrics, manual resolution |

## Conversation lifecycle

```
NEW_NDR -> CONTACT_PENDING -> WAITING_CUSTOMER
  -> COLLECTING_DETAILS -> AWAITING_CONFIRMATION
  -> ACTION_PENDING -> RESOLVED
  -> (or) ESCALATED / REFUSED / OPTED_OUT / RTO_CONFIRMED
```

Conversation state and shipment/TMS state are separate: a conversation can be resolved while the TMS action is still pending or uncertain.

## Golden rule

The LLM proposes; deterministic code validates; the customer confirms; the action ledger deduplicates; the TMS confirms; the timeline proves what happened.

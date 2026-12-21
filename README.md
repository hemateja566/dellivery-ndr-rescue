# Dellivery NDR Rescue — Forward Deployed Engineer Build

A step-by-step implementation of a multilingual, WhatsApp-style delivery rescue
agent with reliable TMS (Transport Management System) integration and an
operations console.

Build objective: turn a failed cash-on-delivery (COD) delivery into a confirmed
next action — without duplicate TMS writes, unsafe promises, or losing the
customer conversation.

## What this solves

About 18% of COD orders fail on the first attempt (unreachable customer, wrong
address, denial/refusal). When a failed shipment becomes a return-to-origin
(RTO), the brand loses roughly ₹150–₹200 per shipment. Manual calling is slow
and expensive. This system:

1. Receives a Non-Delivery Report (NDR) for a failed shipment.
2. Contacts the customer through a WhatsApp-style chat, in their language.
3. Understands the issue, collects and validates a structured resolution
   (reschedule, corrected address + pincode, landmark, prepaid switch,
   refusal/RTO).
4. Confirms the resolution with the customer **before** mutating anything.
5. Writes the approved result back to the TMS idempotently.
6. Exposes the whole process to operations staff via a console (filters, chat,
   human takeover, metrics).

## Recommended stack (from the build guide)

| Layer | Choice | Why |
|-------|--------|-----|
| Backend API | Python 3.11 + FastAPI | Fast dev, typed schemas, async HTTP, automatic OpenAPI |
| Persistence | PostgreSQL + SQLAlchemy 2 + Alembic | Durable state, unique constraints, transactions, migrations |
| HTTP integration | HTTPX | Timeouts, async requests, connection pooling, testable clients |
| LLM | Gemini structured output / JSON schema | Intent & field extraction, behind an adapter (LLM proposes only) |
| Validation | Pydantic | Strict input/output validation, explicit enums |
| Frontend | React + Vite + TypeScript + Tailwind | Fast ops UI and chat simulator |
| Charts | Recharts | Simple KPI and trend visualizations |
| Testing | Pytest + HTTPX TestClient | Unit, integration and contract tests |
| Deployment | Render backend + managed PostgreSQL; Vercel frontend | Straightforward public live link |

## Golden rule

> The LLM proposes; deterministic code validates; the customer confirms; the
> action ledger deduplicates; the TMS confirms; the timeline proves what
> happened.

## Repository structure

```
dellivery-ndr-rescue/
├── backend/                 # FastAPI service (the system of record)
│   ├── app/
│   │   ├── main.py          # App factory, routers, lifespan
│   │   ├── config.py        # Pydantic settings from env
│   │   ├── db/              # SQLAlchemy connection & base
│   │   ├── models/          # SQLAlchemy ORM models
│   │   ├── schemas/         # Pydantic request/response schemas
│   │   ├── repositories/    # DB access layer
│   │   ├── services/        # TMS client, action ledger, safety, validation...
│   │   ├── agents/          # Orchestrator, state machine, extractor, prompts
│   │   └── api/             # Route modules (eval, shipments, conversations...)
│   ├── tests/               # Pytest unit/integration tests
│   ├── scripts/             # Seed, eval harness, migrations helpers
│   ├── alembic.ini / alembic/  # DB migrations
│   ├── requirements.txt
│   └── .env.example
├── frontend/                # React + Vite + TS + Tailwind ops console
│   ├── src/
│   │   ├── pages/           # OpsDashboard, ShipmentDetail, ChatSimulator
│   │   ├── components/
│   │   ├── api/             # Generated-ish fetch client
│   │   └── hooks/
│   ├── package.json
│   └── ...
├── data/                    # LOCAL ONLY — synthetic/masked seed data, never committed PII
├── docs/                    # discovery.md, architecture.md, api-contract.md, evaluation.md
├── scripts/                 # repo-level scripts (eval harness)
├── README.md
└── .gitignore
```

## Conversation lifecycle (state machine)

```
NEW_NDR -> CONTACT_PENDING -> WAITING_CUSTOMER
  -> COLLECTING_DETAILS -> AWAITING_CONFIRMATION
  -> ACTION_PENDING -> RESOLVED
  -> (or) ESCALATED / REFUSED / OPTED_OUT / RTO_CONFIRMED
```

Conversation state and shipment/TMS state are kept **separate**: a conversation
can be resolved while the TMS action is still pending or uncertain. The UI shows
that distinction.

## Success metrics

- Contacted: unique NDR shipments with a successful outbound attempt.
- Resolved: conversation reached a valid terminal outcome (not just a reply).
- Rescued: eligible shipment has a **confirmed, successful TMS action** that
  prevents immediate RTO (counted only after TMS reconciliation).
- Rescue rate: rescued ÷ eligible NDR shipments contacted.
- Estimated gross savings: rescued × ₹150–₹200 (label as estimate).

## Safety rules (non-negotiable, cannot be disabled by brand config)

- STOP (any case/whitespace variant) → opt-out, suppress all future outbound,
  audit event. No LLM call made for STOP.
- Abusive / off-topic text → polite close or escalation. Never argue or threaten.
- Deterministic guard: never promise refunds, discounts, compensation or
  delivery guarantees. Replace any such model output with a safe response.
- Explicit customer confirmation required before any TMS mutation.
- PII masked in prompts and logs; original data kept access-controlled.
- Idempotent TMS writes: duplicate logical action → one TMS mutation.

## Evaluation endpoints (exact contract — do not change paths or field names)

`POST /api/eval/conversations`
  request:  { "awb": "...", "tms_api_key": "..." }
  response: { "conversation_id": "...", "messages": [{"text": "..."}] }

`POST /api/eval/conversations/{id}/messages`
  request:  { "text": "..." }
  response: { "messages": [{"text": "..."}] }

The message endpoint must **not return** until any required TMS write-back /
reconciliation is finished (synchronous for evaluation).

## Getting started

```bash
# Backend
cd backend
cp .env.example .env          # fill in values; never commit .env
python -m venv .venv
.venv\Scripts\activate        # Windows
pip install -r requirements.txt
alembic upgrade head          # apply migrations
uvicorn app.main:app --reload

# Frontend
cd ../frontend
npm install
npm run dev                   # Vite dev server, set VITE_API_BASE_URL
```

See `backend/README.md`, `docs/discovery.md`, `docs/architecture.md` and
`docs/api-contract.md` for details.

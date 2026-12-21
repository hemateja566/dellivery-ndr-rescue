# Dellivery NDR Rescue — Backend

FastAPI service implementing the NDR rescue workflow (see root README and
`docs/` for the full build guide).

## Stack
Python 3.11 · FastAPI · SQLAlchemy 2 + Alembic · PostgreSQL · HTTPX ·
Pydantic · Gemini (structured output) · Pytest

## Directory layout
```
backend/
├── app/
│   ├── main.py           # FastAPI factory + routers + lifespan
│   ├── config.py         # pydantic-settings (env vars)
│   ├── db/               # engine, session, Base
│   ├── models/           # SQLAlchemy ORM models
│   ├── schemas/          # Pydantic request/response schemas
│   ├── repositories/     # DB access layer
│   ├── services/         # tms_client, tms_actions, safety, pii, validation...
│   ├── agents/           # orchestrator, state_machine, extractor, prompts
│   └── api/              # health, eval, shipments, conversations, operators, metrics
├── tests/                # pytest
├── alembic/              # migrations
├── requirements.txt
├── .env.example          # copy to .env and fill in (never commit .env)
└── README.md
```

## Local setup
```bash
cd backend
cp .env.example .env
# edit .env with your values (GEMINI_API_KEY, DATABASE_URL, TMS_MODE=mock works locally)

python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
# source .venv/bin/activate

pip install -r requirements.txt

# Apply migrations
alembic upgrade head

# Run the server
uvicorn app.main:app --reload
```
The API will be at http://localhost:8000 and the OpenAPI docs at http://localhost:8000/docs.

## Evaluation hooks
The two eval routes live at:
- `POST /api/eval/conversations`
- `POST /api/eval/conversations/{id}/messages`

They are disabled by default (`ENABLE_EVAL_HOOKS=false`). Enable them only in
the deployed eval environment by setting `ENABLE_EVAL_HOOKS=true`.

## Testing
```bash
pytest
```

## Golden rule
The LLM proposes; deterministic code validates; the customer confirms; the
action ledger deduplicates; the TMS confirms; the timeline proves what happened.

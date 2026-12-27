"""Application configuration.

All settings come from environment variables (with sensible local defaults) so
we never bake secrets or environment-specific values into source code.

Use `backend/.env.example` as a template. Never commit a real `.env` — add it
to `.gitignore`.

Security note: API keys are read into memory only. Never log them and never
include them in TMS request payloads persisted to the audit ledger.
"""
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="",
        extra="ignore",
    )

    # ---- Application ----
    app_env: str = "development"          # development | staging | production
    log_level: str = "INFO"

    # ---- Database (PostgreSQL) ----
    database_url: str = (
        "postgresql+psycopg://postgres:postgres@localhost:5432/dellivery"
    )

    # ---- LLM (Gemini) ----
    # The model only PROPOSES extractions; deterministic code validates and the
    # customer confirms before anything is written to the TMS.
    gemini_api_key: Optional[str] = None
    gemini_model: str = "gemini-3.6-flash"   # optional fallback; rules run first

    # ---- Transport Management System (TMS) sandbox ----
    # Use the EXACT base URL, header names and routes from the live sandbox docs.
    # Current sandbox: https://d2fx6o52qv8n2b.cloudfront.net
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_api_key: Optional[str] = None        # local/dev only; eval key takes precedence per request
    tms_mode: str = "mock"                   # mock | real  (mock = run without a live sandbox)
    tms_timeout_seconds: float = 10.0
    tms_max_retries: int = 4
    tms_backoff_seconds: float = 0.4
    # Stay under the documented 30 requests/minute limit; shared across the app.
    tms_rate_limit_per_minute: int = 28

    # ---- Evaluation hooks ----
    # Enable only in the deployed eval environment. When disabled the eval
    # routes return a clear 404/disabled response.
    enable_eval_hooks: bool = False

    # ---- Security ----
    # Used to encrypt sensitive values at rest (where feasible).
    pii_encryption_key: Optional[str] = None
    cors_origins: str = "http://localhost:5173"

    # ---- Business rules ----
    max_reminders: int = 1                   # one reminder per conversation
    reminder_delay_minutes: int = 60

    # ---- Ops console ----
    ops_token: Optional[str] = None          # if set, ops APIs require X-Ops-Token

    # ---- Cost model (INR), used for cost per rescued shipment ----
    channel_cost_per_conversation_inr: float = 0.0
    llm_cost_per_call_inr: float = 0.02

    # ---- NDR polling ----
    ndr_poll_seconds: int = 0               # 0 = no background polling


settings = Settings()

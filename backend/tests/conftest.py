"""Pytest configuration and shared fixtures for the Dellivery NDR Rescue backend.

Tests use an in-memory SQLite database so they run without PostgreSQL, and the
FakeTMSClient so they run without a live TMS sandbox or API keys.
"""
import asyncio
import os
import uuid

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_dellivery.db")
os.environ.setdefault("GEMINI_API_KEY", "")
os.environ.setdefault("TMS_MODE", "mock")
os.environ.setdefault("ENABLE_EVAL_HOOKS", "false")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

from app.db.session import Base
from app.config import settings
from app.main import create_app
from app.services.tms_actions import TmsActionService
from app.services.tms_client import FakeTMSClient
from app.agents.extractor import Extractor


@pytest.fixture(scope="session")
def engine():
    """SQLite in-memory engine shared across the test session."""
    return create_engine(settings.database_url, connect_args={"check_same_thread": False})


@pytest.fixture(scope="session", autouse=True)
def create_schema(engine):
    # Idempotent: start from a clean file so reruns don't hit "index already
    # exists" on the leftover test_dellivery.db.
    Base.metadata.drop_all(bind=engine, checkfirst=True)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def db(engine):
    """Fresh session per test; rolls back changes after each test."""
    connection = engine.connect()
    transaction = connection.begin()
    session = sessionmaker(bind=connection)()
    yield session
    session.close()
    transaction.rollback()
    connection.close()


@pytest.fixture
def client(db):
    """FastAPI TestClient with the DB dependency overridden to the test session."""
    app = create_app()

    def override_get_db():
        yield db

    app.dependency_overrides[__import__("app.api.deps", fromlist=["get_db"]).get_db] = override_get_db
    return TestClient(app)


@pytest.fixture
def tms_service(db):
    return TmsActionService(db=db, tms_client=FakeTMSClient())


@pytest.fixture
def extractor():
    return Extractor(gemini_api_key=None)


# --- Helpers to build a shipment + conversation in tests ---

def make_shipment(db, awb="AWB1001", ndr_reason="customer_unreachable"):
    from app.repositories import upsert_shipment
    return upsert_shipment(
        db, awb=awb,
        defaults={"ndr_reason": ndr_reason, "tms_status": "NDR_CREATED"},
    )


def make_conversation(db, shipment, state="WAITING_CUSTOMER"):
    from app.repositories import create_conversation, update_conversation_state
    c = create_conversation(db, shipment.id)
    update_conversation_state(db, c.id, state)
    db.commit()
    return c

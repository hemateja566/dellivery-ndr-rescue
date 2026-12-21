"""Health endpoints.

/health   — lightweight liveness check (no secrets, no PII).
/ready    — readiness check; verifies database connectivity.
"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import text

from app.db.session import get_db, engine

router = APIRouter(tags=["health"])


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/ready")
def ready(db: Session = Depends(get_db)):
    """Check the database is reachable by running a trivial query."""
    db.execute(text("SELECT 1"))
    return {"status": "ready"}

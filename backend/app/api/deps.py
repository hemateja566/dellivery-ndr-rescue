"""Route dependencies.

Provides the DB session and TMS action service shared across route
handlers. Creating them here keeps routes thin and testable.
"""
from typing import Generator, Optional

import secrets
from fastapi import Depends, HTTPException, Header
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.agents.orchestrator import Orchestrator
from app.config import settings
from app.services.tms_actions import TmsActionService


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def require_ops(x_ops_token: Optional[str] = Header(None)):
    if settings.ops_token and not secrets.compare_digest(x_ops_token or "", settings.ops_token):
        raise HTTPException(status_code=401, detail="ops token required")


def get_tms_service(db: Session = Depends(get_db)) -> TmsActionService:
    return TmsActionService(db=db)

"""Route dependencies.

Provides the DB session, extractor and TMS action service shared across route
handlers. Creating them here keeps routes thin and testable.
"""
from typing import Generator

from fastapi import Depends
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.agents.extractor import Extractor
from app.agents.orchestrator import Orchestrator
from app.services.tms_actions import TmsActionService
from app.config import settings


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_extractor() -> Extractor:
    return Extractor(
        gemini_api_key=settings.gemini_api_key,
        model=settings.gemini_model,
    )


def get_tms_service(db: Session = Depends(get_db)) -> TmsActionService:
    return TmsActionService(db=db)

"""Per-brand settings: tone, allowed actions, languages."""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.models import BrandConfig
from app.repositories import get_brand_config

router = APIRouter(tags=["brands"])


class BrandSettings(BaseModel):
    tone: Optional[str] = None  # "friendly" or "formal"
    allowed_actions: Optional[List[str]] = None  # reschedule, address_update, prepaid, refusal


@router.get("/brands/{brand}")
def read_brand(brand: str, db: Session = Depends(get_db)):
    row = get_brand_config(db, brand)
    return {
        "brand": brand,
        "tone": row.tone if row else None,
        "allowed_actions": row.allowed_actions if row else None,
    }


@router.put("/brands/{brand}")
def write_brand(brand: str, body: BrandSettings, db: Session = Depends(get_db)):
    row = get_brand_config(db, brand) or BrandConfig(brand_id=brand)
    row.tone = body.tone
    row.allowed_actions = body.allowed_actions
    db.add(row)
    db.commit()
    return read_brand(brand, db)

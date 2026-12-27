"""Remember which TMS key each conversation was started with.

The evaluator supplies a key once, at start; later write-backs must use it.
Keys are encrypted before storage (PII_ENCRYPTION_KEY, or a per-process key if
unset, in which case a restart ends open evaluation conversations).
"""
from __future__ import annotations

import base64
import hashlib
import uuid
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.orm import Session

from app.config import settings
from app.models import ConversationSecret
from app.services.tms_client import key_fingerprint

_secret = settings.pii_encryption_key
_fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(_secret.encode()).digest())
                 if _secret else Fernet.generate_key())


def remember_key(db: Session, conversation_id: uuid.UUID, api_key: Optional[str]) -> None:
    db.merge(ConversationSecret(
        conversation_id=conversation_id,
        tenant=key_fingerprint(api_key),
        key_encrypted=_fernet.encrypt(api_key.encode()).decode() if api_key else None,
    ))


def key_for(db: Session, conversation_id: uuid.UUID) -> Optional[str]:
    row = db.get(ConversationSecret, conversation_id)
    if not row or not row.key_encrypted:
        return None
    try:
        return _fernet.decrypt(row.key_encrypted.encode()).decode()
    except InvalidToken:
        raise RuntimeError("conversation key cannot be decrypted; start a new conversation")


def tenant_opted_out(db: Session, shipment_id: uuid.UUID, api_key: Optional[str]) -> bool:
    from app.models import Conversation
    return db.query(Conversation).join(
        ConversationSecret, ConversationSecret.conversation_id == Conversation.id
    ).filter(
        Conversation.shipment_id == shipment_id,
        Conversation.opted_out_at.isnot(None),
        ConversationSecret.tenant == key_fingerprint(api_key),
    ).first() is not None

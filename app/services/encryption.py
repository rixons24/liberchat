"""
Public keys for end-to-end encrypted text messages.

All encryption and decryption happens in the browser (see the Double Ratchet
code in frontend/index.html). The server stores each user's public key and
passes on messages it cannot read. Photos, videos and voice notes are not
covered: they have to be readable here for the child-safety scan.
"""

import base64
import binascii
import json
import uuid
from datetime import datetime

from sqlalchemy import Column, String, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import UUID

from app.database import Base

MAX_ENVELOPE_CHARS = 16_000


class IdentityKey(Base):
    """One public key per user. The private key never leaves their browser."""
    __tablename__ = "identity_keys"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, unique=True, index=True)
    public_key_b64 = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


def is_valid_public_key(public_key_b64: str) -> bool:
    """An uncompressed P-256 point: 65 bytes, the first one 0x04."""
    try:
        raw = base64.b64decode(public_key_b64, validate=True)
    except (binascii.Error, ValueError):
        return False
    return len(raw) == 65 and raw[0] == 4


def is_encrypted_envelope(value) -> bool:
    """Refuses plain text, so a client bug can't leak a readable message."""
    if not isinstance(value, str) or len(value) > MAX_ENVELOPE_CHARS:
        return False
    try:
        data = json.loads(value)
    except ValueError:
        return False
    return (
        isinstance(data, dict)
        and isinstance(data.get("header"), dict)
        and isinstance(data["header"].get("ratchetPub"), str)
        and isinstance(data.get("iv"), str)
        and isinstance(data.get("ciphertext"), str)
    )


def publish_identity_key(db, user_id: uuid.UUID, public_key_b64: str) -> None:
    existing = db.query(IdentityKey).filter_by(user_id=user_id).first()
    if existing:
        existing.public_key_b64 = public_key_b64
    else:
        db.add(IdentityKey(user_id=user_id, public_key_b64=public_key_b64))
    db.commit()


def fetch_identity_key(db, user_id: uuid.UUID) -> str | None:
    row = db.query(IdentityKey).filter_by(user_id=user_id).first()
    return row.public_key_b64 if row else None

import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from app.schemas.post import NoteOut


class ThreadStartRequest(BaseModel):
    post_id: uuid.UUID


class ThreadOut(BaseModel):
    id: uuid.UUID
    post_id: Optional[uuid.UUID]
    user_a_id: uuid.UUID
    user_b_id: uuid.UUID
    other_user_handle: str
    frozen: bool
    note: Optional[NoteOut] = None
    created_at: datetime


class MessageOut(BaseModel):
    id: uuid.UUID
    sender_id: uuid.UUID
    ciphertext: Optional[str]
    media_id: Optional[uuid.UUID]
    media_info: Optional[dict] = None
    created_at: datetime


class ThreadSummaryOut(BaseModel):
    id: uuid.UUID
    other_user_handle: str
    last_message_at: datetime
    last_message_from_me: bool
    unread: bool
    reported: bool
    note: Optional[NoteOut] = None


class IdentityKeyIn(BaseModel):
    public_key_b64: str

import uuid
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

from app.models.report import ReportReason


class SnapshotMessage(BaseModel):
    id: Optional[str] = Field(None, max_length=64)
    sender: Literal["reporter", "reported"]
    text: Optional[str] = Field(None, max_length=8000)
    media_type: Optional[str] = Field(None, max_length=16)
    time: Optional[str] = Field(None, max_length=64)


class ReportCreate(BaseModel):
    reason: ReportReason
    detail_text: Optional[str] = Field(None, max_length=2000)
    post_id: Optional[uuid.UUID] = None
    thread_id: Optional[uuid.UUID] = None

    # What the reporter's own screen showed. The server can't read encrypted
    # messages, so this is the only text a moderator can review. It is the
    # reporter's account of the chat, not independent proof.
    snapshot: list[SnapshotMessage] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def one_target(self):
        if bool(self.post_id) == bool(self.thread_id):
            raise ValueError("Report either a post or a conversation.")
        return self

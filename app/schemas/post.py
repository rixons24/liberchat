from datetime import datetime
from typing import Literal, Optional
import uuid

from pydantic import BaseModel, Field, field_validator

Tag = Literal["CASUAL", "FRIENDS", "ACTIVITY", "SERIOUS", "NSFW", "OTHER"]


class PostCreate(BaseModel):
    body_text: str = Field(..., max_length=2000)
    intent_tags: list[Tag] = Field(default_factory=list, max_length=6)
    location_label: Optional[str] = Field(None, max_length=120)

    @field_validator("body_text")
    @classmethod
    def not_blank(cls, v: str):
        if not v.strip():
            raise ValueError("Post text is required.")
        return v.strip()


class PostOut(BaseModel):
    """No author id: it would let readers link one person's posts together."""
    id: uuid.UUID
    is_mine: bool
    body_text: str
    intent_tags: list[str]
    location_label: Optional[str]
    created_at: datetime
    expires_at: datetime

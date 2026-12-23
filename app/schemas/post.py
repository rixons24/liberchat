from datetime import datetime
from typing import Literal, Optional
import uuid

from pydantic import BaseModel, Field, field_validator

Tag = Literal["CASUAL", "FRIENDS", "ACTIVITY", "SERIOUS", "NSFW", "OTHER"]
Picture = Literal["glasses", "ball", "bike", "mug", "book", "radio", "dice", "key"]
MAX_POST_CHARS = 240


class PostCreate(BaseModel):
    body_text: str = Field(..., max_length=MAX_POST_CHARS)
    intent_tags: list[Tag] = Field(default_factory=list, max_length=6)
    location_label: Optional[str] = Field(None, max_length=40)
    picture: Optional[Picture] = None

    @field_validator("location_label")
    @classmethod
    def tidy_area(cls, v: Optional[str]):
        return " ".join((v or "").split()) or None

    @field_validator("body_text")
    @classmethod
    def not_blank(cls, v: str):
        if not v.strip():
            raise ValueError("Post text is required.")
        return v.strip()


class PostOut(BaseModel):
    """No author id: it would let readers link one person's posts together."""
    id: uuid.UUID
    box_number: int
    is_mine: bool
    body_text: str
    intent_tags: list[str]
    location_label: Optional[str]
    picture: Optional[str]
    created_at: datetime
    expires_at: datetime


class AreaOut(BaseModel):
    name: str
    count: int


class NoteOut(BaseModel):
    """The post a conversation started from. Its text goes when the post does."""
    box_number: int
    is_mine: bool
    tags: list[str]
    picture: Optional[str]
    location_label: Optional[str]
    body_text: Optional[str]

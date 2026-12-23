from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints

Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class ModerationAction(BaseModel):
    action: Literal[
        "dismiss", "remove_content", "remove_and_strike", "remove_and_ban", "remove_ban_and_report_ncmec",
    ]
    note: Note


class UserBanRequest(BaseModel):
    note: Note


class EvidenceFiled(BaseModel):
    reference: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]

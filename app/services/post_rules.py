"""
A small check that runs before a post goes live. It only catches the clear
cases. Reports and moderators remain the main safety net.
"""

import re

_NUM = r"(?:1[0-7]|[1-9])"
_UNDERAGE = [
    re.compile(rf"\b{_NUM}\s*(?:yo|y/o|yrs?\.?(?:\s*old)?|years?[\s-]*old)\b", re.I),
    re.compile(rf"\b(?:i'?m|i am|im|age|aged|nina(?: miaka)?|miaka|umri(?: wa)?(?: miaka)?)\s*:?\s*{_NUM}\b(?!\s*(?:km|min|pm|am|:|\.\d|st|nd|rd|th|%))", re.I),
    re.compile(r"\b(?:barely\s+legal|jail\s*bait|under\s*age)\b", re.I),
]
_PHONE = re.compile(r"(?:\+|\b0)\d(?:[\s.\-]?\d){7,13}\b")
_LINK = re.compile(r"(?:https?://|www\.|\bwa\.me/|\bt\.me/)", re.I)


def problem_with(text: str) -> str | None:
    if any(p.search(text) for p in _UNDERAGE):
        return "LiberChat is for adults only. This post mentions an age under 18, so it can't be published."
    if _PHONE.search(text):
        return "Leave phone numbers out of public posts. You can share one in a private chat."
    if _LINK.search(text):
        return "Links aren't allowed in public posts."
    return None

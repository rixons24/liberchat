"""
Child-safety scanning for photos and videos (Thorn Safer or similar).

NOT BUILT YET. Until scan() really calls a provider, INTEGRATED stays False
and photo and video uploads are refused, whatever the settings say. A key
alone must never turn uploads on, because nothing would be scanned.
"""

from dataclasses import dataclass

from app.config import settings

INTEGRATED = False


@dataclass
class ScanResult:
    hit: bool
    classifier_score: float = 0.0
    raw: dict | None = None


def is_ready() -> bool:
    return INTEGRATED and bool(settings.safer_api_key)


async def scan(media_bytes: bytes, media_type: str) -> ScanResult:
    raise NotImplementedError("Connect a scanning provider before accepting media.")

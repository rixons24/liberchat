"""
View-once media: scan, store, let one person view it, delete it.
"""

import logging
import uuid
from datetime import datetime, timedelta

from app.config import settings
from app.models.media import Media, MediaLifecycleStatus, MediaScanStatus, MediaType
from app.services import scan_client, storage_client
from app.services.csam_response import record_flagged_upload

log = logging.getLogger("liberchat.media")

MAX_DURATION_SECONDS = {MediaType.video: 60, MediaType.audio: 120}
UNSENT_UPLOAD_HOURS = 1


def allowed_types() -> list[MediaType]:
    if not settings.media_uploads_enabled:
        return []
    # No scanner exists for voice notes, so they rely on reports and review.
    return list(MediaType) if scan_client.is_ready() else [MediaType.audio]


async def upload_media(
    db, uploader_id: uuid.UUID, media_type: MediaType, data: bytes,
    duration_seconds: int | None = None, nsfw: bool = False,
) -> Media:
    cap = MAX_DURATION_SECONDS.get(media_type)
    if cap and duration_seconds and duration_seconds > cap:
        raise ValueError(f"{media_type.value.capitalize()} can be up to {cap} seconds long.")

    media = Media(
        id=uuid.uuid4(), uploader_id=uploader_id, type=media_type, nsfw=nsfw,
        storage_key=f"media/{uuid.uuid4()}", duration_seconds=duration_seconds,
        scan_status=MediaScanStatus.pending, lifecycle_status=MediaLifecycleStatus.available,
    )
    db.add(media)
    db.commit()

    # Scanned before it is stored. With view-once media, a later scan could
    # finish after the file has been seen and deleted.
    if media_type in (MediaType.image, MediaType.video):
        try:
            result = await scan_client.scan(data, media_type=media_type.value)
        except Exception:
            log.exception("Scan failed for media %s, so it was refused", media.id)
            media.scan_status = MediaScanStatus.error
            db.commit()
            return media
        media.scan_provider = "thorn_safer"
        media.scan_completed_at = datetime.utcnow()
        if result.hit:
            media.scan_status = MediaScanStatus.flagged
            evidence_key = f"evidence/{media.id}"
            await storage_client.put_object(evidence_key, data)
            record_flagged_upload(db, media, result, evidence_key)
            return media

    await storage_client.put_object(media.storage_key, data)
    media.scan_status = MediaScanStatus.clear
    db.commit()
    return media


async def start_view_session(db, media: Media) -> str:
    if media.held_for_report or media.lifecycle_status == MediaLifecycleStatus.held_for_report:
        raise PermissionError("This is being held while a report is reviewed.")
    if media.lifecycle_status == MediaLifecycleStatus.consumed:
        raise ValueError("This is no longer available.")
    if media.scan_status != MediaScanStatus.clear:
        raise PermissionError("This isn't available.")

    if media.lifecycle_status == MediaLifecycleStatus.available:
        media.lifecycle_status = MediaLifecycleStatus.viewing
        media.session_started_at = datetime.utcnow()
    media.view_count = (media.view_count or 0) + 1
    media.session_last_heartbeat_at = datetime.utcnow()
    db.commit()
    return await storage_client.get_signed_url(media.storage_key)


async def delete_media(db, media: Media) -> None:
    await storage_client.delete_object(media.storage_key)
    media.lifecycle_status = MediaLifecycleStatus.consumed
    media.held_for_report = False
    media.consumed_at = datetime.utcnow()
    db.commit()


async def end_view_session(db, media: Media) -> None:
    """Deletes the file, unless a report is holding it as evidence."""
    db.refresh(media)
    if media.held_for_report:
        media.lifecycle_status = MediaLifecycleStatus.held_for_report
        db.commit()
    elif media.lifecycle_status != MediaLifecycleStatus.consumed:
        await delete_media(db, media)


async def sweep_abandoned_sessions(db) -> None:
    """Viewers that crashed or lost connection, and uploads never sent."""
    now = datetime.utcnow()
    stuck = db.query(Media).filter(
        Media.lifecycle_status == MediaLifecycleStatus.viewing,
        Media.session_last_heartbeat_at < now - timedelta(minutes=settings.media_session_timeout_minutes),
    ).all()
    for media in stuck:
        await end_view_session(db, media)

    unsent = db.query(Media).filter(
        Media.lifecycle_status == MediaLifecycleStatus.available,
        Media.scan_status == MediaScanStatus.clear,
        Media.message_id.is_(None),
        Media.uploaded_at < now - timedelta(hours=UNSENT_UPLOAD_HOURS),
    ).all()
    for media in unsent:
        await delete_media(db, media)

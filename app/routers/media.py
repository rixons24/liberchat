import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from app.config import settings
from app.core.deps import get_db, get_current_user
from app.core.rate_limit import limiter
from app.models.dm import DMThread, Message
from app.models.media import Media, MediaScanStatus, MediaType
from app.models.user import User, UserStatus
from app.services import live, media_pipeline
from app.services.blocks import is_blocked_between

router = APIRouter()


@router.post("/upload")
@limiter.limit("30/hour")
async def upload_media(
    request: Request, file: UploadFile, media_type: MediaType = Form(...),
    duration_seconds: int | None = Form(None), nsfw: bool = Form(False),
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    if media_type not in media_pipeline.allowed_types():
        raise HTTPException(status_code=503, detail="Sending this kind of file isn't available yet.")
    if current_user.status == UserStatus.suspended_dm:
        raise HTTPException(status_code=403, detail="Your account is under review, so you can't send files right now.")
    data = await file.read(settings.media_max_bytes + 1)
    if len(data) > settings.media_max_bytes:
        raise HTTPException(status_code=413, detail=f"Files can be up to {settings.media_max_bytes // (1024 * 1024)} MB.")
    if not data:
        raise HTTPException(status_code=400, detail="That file is empty.")
    try:
        media = await media_pipeline.upload_media(db, current_user.id, media_type, data, duration_seconds, nsfw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if media.scan_status == MediaScanStatus.flagged:
        raise HTTPException(status_code=403, detail="Content rejected.")
    if media.scan_status != MediaScanStatus.clear:
        raise HTTPException(status_code=503, detail="We couldn't check this file. Please try again later.")
    return {"media_id": str(media.id), "status": media.scan_status}


def _received_media(db: Session, media_id: uuid.UUID, me: User) -> tuple[Media, Message]:
    """Only the person it was sent to may open a file or end its session."""
    media = db.get(Media, media_id)
    message = db.query(Message).filter_by(media_id=media_id).first() if media else None
    thread = db.get(DMThread, message.thread_id) if message else None
    if (
        not thread or message.sender_id == me.id or me.id not in (thread.user_a_id, thread.user_b_id)
        or is_blocked_between(db, thread.user_a_id, thread.user_b_id)
    ):
        raise HTTPException(status_code=404, detail="Media not found.")
    return media, message


@router.post("/{media_id}/view")
async def view_media(media_id: uuid.UUID, db: Session = Depends(get_db), me: User = Depends(get_current_user)):
    media, _ = _received_media(db, media_id, me)
    try:
        signed_url = await media_pipeline.start_view_session(db, media)
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    return {"signed_url": signed_url, "view_count": media.view_count}


@router.post("/{media_id}/heartbeat")
async def heartbeat(media_id: uuid.UUID, db: Session = Depends(get_db), me: User = Depends(get_current_user)):
    media, _ = _received_media(db, media_id, me)
    media.session_last_heartbeat_at = datetime.utcnow()
    db.commit()
    return {"ok": True}


@router.post("/{media_id}/end-session")
async def end_session(media_id: uuid.UUID, db: Session = Depends(get_db), me: User = Depends(get_current_user)):
    media, message = _received_media(db, media_id, me)
    await media_pipeline.end_view_session(db, media)
    await live.push(message.thread_id, message.sender_id, {
        "type": "media_viewed", "media_id": str(media.id), "view_count": media.view_count,
    })
    return {"status": media.lifecycle_status}

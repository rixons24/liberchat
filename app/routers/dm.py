"""
Private conversations. The socket signs in with its first message rather than
a token in the address, because addresses end up in server logs.
"""

import asyncio
import json
import time
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db, user_from_token
from app.core.rate_limit import limiter
from app.database import SessionLocal
from app.models.dm import DMThread, Message
from app.models.media import Media, MediaLifecycleStatus, MediaScanStatus
from app.models.post import Post, PostStatus
from app.models.report import ThreadRead
from app.models.user import User, UserStatus
from app.schemas.dm import IdentityKeyIn, MessageOut, ThreadOut, ThreadStartRequest, ThreadSummaryOut
from app.schemas.post import NoteOut
from app.services import encryption, live
from app.services.blocks import hidden_user_ids, is_blocked_between

router = APIRouter()

AUTH_TIMEOUT_SECONDS = 10
MAX_MESSAGES_PER_10_SECONDS = 20


def _other_id(thread: DMThread, user_id):
    return thread.user_b_id if thread.user_a_id == user_id else thread.user_a_id


def _own_thread(db: Session, thread_id, user: User) -> DMThread:
    thread = db.get(DMThread, thread_id)
    if (
        not thread
        or user.id not in (thread.user_a_id, thread.user_b_id)
        or is_blocked_between(db, thread.user_a_id, thread.user_b_id)
    ):
        raise HTTPException(status_code=404, detail="This conversation isn't available.")
    return thread


def _mark_read(db: Session, thread_id, user_id):
    read = db.query(ThreadRead).filter_by(thread_id=thread_id, user_id=user_id).first()
    if read:
        read.last_read_at = datetime.utcnow()
    else:
        db.add(ThreadRead(thread_id=thread_id, user_id=user_id, last_read_at=datetime.utcnow()))
    db.commit()


def _note(db: Session, thread: DMThread, user: User) -> NoteOut | None:
    post = db.get(Post, thread.post_id) if thread.post_id else None
    if not post:
        return None
    # People are told a note is gone after three days or when it's taken down,
    # so its text goes from the chat then too.
    up = post.status == PostStatus.active and post.expires_at > datetime.utcnow()
    return NoteOut(
        box_number=post.box_number, is_mine=post.author_id == user.id, tags=post.intent_tags or [],
        picture=post.picture, location_label=post.location_label, body_text=post.body_text if up else None,
    )


def _thread_out(db: Session, thread: DMThread, user: User) -> ThreadOut:
    other = db.get(User, _other_id(thread, user.id))
    return ThreadOut(
        id=thread.id, post_id=thread.post_id, user_a_id=thread.user_a_id, user_b_id=thread.user_b_id,
        other_user_handle=other.handle, frozen=bool(thread.blocked), created_at=thread.created_at,
        note=_note(db, thread, user),
    )


def _media_info(media: Media | None) -> dict | None:
    if not media:
        return None
    return {
        "type": media.type.value,
        "nsfw": bool(media.nsfw),
        "consumed": media.lifecycle_status == MediaLifecycleStatus.consumed,
        "view_count": media.view_count or 0,
    }


@router.get("/threads", response_model=list[ThreadSummaryOut])
async def list_threads(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    hidden = hidden_user_ids(db, current_user.id)
    threads = db.query(DMThread).filter(
        (DMThread.user_a_id == current_user.id) | (DMThread.user_b_id == current_user.id)
    ).order_by(DMThread.last_message_at.desc()).limit(200).all()

    result = []
    for t in threads:
        other_id = _other_id(t, current_user.id)
        if other_id in hidden:
            continue
        last = db.query(Message).filter_by(thread_id=t.id).order_by(Message.created_at.desc()).first()
        if not last:
            continue  # opened but nothing was ever sent
        read = db.query(ThreadRead).filter_by(thread_id=t.id, user_id=current_user.id).first()
        mine = last.sender_id == current_user.id
        result.append(ThreadSummaryOut(
            id=t.id,
            other_user_handle=db.get(User, other_id).handle,
            last_message_at=t.last_message_at,
            last_message_from_me=mine,
            unread=not mine and (read is None or last.created_at > read.last_read_at),
            reported=bool(t.blocked),
            note=_note(db, t, current_user),
        ))
    return result


@router.post("/identity-key")
@limiter.limit("20/hour")
async def publish_identity_key(
    request: Request, payload: IdentityKeyIn, db: Session = Depends(get_db), me: User = Depends(get_current_user),
):
    if not encryption.is_valid_public_key(payload.public_key_b64):
        raise HTTPException(status_code=400, detail="That isn't a valid public key.")
    encryption.publish_identity_key(db, me.id, payload.public_key_b64)
    return {"message": "Identity key published."}


@router.get("/thread/{thread_id}/keys")
async def get_thread_keys(thread_id: uuid.UUID, db: Session = Depends(get_db), me: User = Depends(get_current_user)):
    """The other person's current public key, and the one the server holds for me."""
    thread = _own_thread(db, thread_id, me)
    return {
        "mine": encryption.fetch_identity_key(db, me.id),
        "theirs": encryption.fetch_identity_key(db, _other_id(thread, me.id)),
    }


@router.post("/thread/start", response_model=ThreadOut)
@limiter.limit("60/hour")
async def start_thread(
    request: Request, payload: ThreadStartRequest,
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    post = db.get(Post, payload.post_id)
    if not post:
        raise HTTPException(status_code=404, detail="This post is no longer available.")
    if post.author_id == current_user.id:
        raise HTTPException(
            status_code=409, detail="This is your own post. Check your Messages tab to see responses.",
        )
    if is_blocked_between(db, current_user.id, post.author_id):
        raise HTTPException(status_code=404, detail="This post is no longer available.")

    thread = db.query(DMThread).filter_by(
        post_id=post.id, user_a_id=current_user.id, user_b_id=post.author_id,
    ).first()
    if not thread:
        if post.status != PostStatus.active or post.expires_at < datetime.utcnow():
            raise HTTPException(status_code=404, detail="This post is no longer available.")
        if current_user.status == UserStatus.suspended_dm:
            raise HTTPException(status_code=403, detail="Your account is under review, so you can't message people right now.")
        thread = DMThread(post_id=post.id, user_a_id=current_user.id, user_b_id=post.author_id)
        db.add(thread)
        db.commit()
    _mark_read(db, thread.id, current_user.id)
    return _thread_out(db, thread, current_user)


@router.get("/thread/{thread_id}", response_model=ThreadOut)
async def get_thread(thread_id: uuid.UUID, db: Session = Depends(get_db), me: User = Depends(get_current_user)):
    thread = _own_thread(db, thread_id, me)
    _mark_read(db, thread.id, me.id)
    return _thread_out(db, thread, me)


@router.post("/thread/{thread_id}/read")
async def mark_thread_read(thread_id: uuid.UUID, db: Session = Depends(get_db), me: User = Depends(get_current_user)):
    _mark_read(db, _own_thread(db, thread_id, me).id, me.id)
    return {"ok": True}


@router.get("/thread/{thread_id}/messages", response_model=list[MessageOut])
async def get_thread_messages(thread_id: uuid.UUID, db: Session = Depends(get_db), me: User = Depends(get_current_user)):
    thread = _own_thread(db, thread_id, me)
    _mark_read(db, thread.id, me.id)
    rows = (
        db.query(Message, Media).outerjoin(Media, Message.media_id == Media.id)
        .filter(Message.thread_id == thread.id).order_by(Message.created_at.asc()).all()
    )
    return [
        MessageOut(
            id=m.id, sender_id=m.sender_id, ciphertext=m.ciphertext,
            media_id=m.media_id, media_info=_media_info(media), created_at=m.created_at,
        )
        for m, media in rows
    ]


def _save_message(thread_id: uuid.UUID, token: str, data: dict) -> tuple[dict, str]:
    """
    Checks everything again for each message, since a ban, block or report can
    happen while the chat is open. Returns the event and who should get it.
    Raises ValueError with a message the sender can read.
    """
    with SessionLocal() as db:
        user = user_from_token(db, token)
        thread = db.get(DMThread, thread_id)
        if not user or user.status == UserStatus.banned or not thread:
            raise ValueError("Your session has ended. Please log in again.")
        if user.status == UserStatus.suspended_dm:
            raise ValueError("Your account is under review, so you can't send messages right now.")
        if thread.blocked:
            raise ValueError("This conversation is frozen while a report is reviewed.")
        other_id = _other_id(thread, user.id)
        if is_blocked_between(db, user.id, other_id):
            raise ValueError("This conversation isn't available any more.")
        if db.get(User, other_id).status == UserStatus.banned:
            raise ValueError("This person's account is no longer available.")

        ciphertext, media_id = data.get("ciphertext"), data.get("media_id")
        media = None
        if media_id:
            try:
                media = db.get(Media, uuid.UUID(str(media_id)))
            except ValueError:
                media = None
            if (
                not media or media.uploader_id != user.id or media.message_id is not None
                or media.scan_status != MediaScanStatus.clear
            ):
                raise ValueError("That file can't be sent.")
        if ciphertext is not None and not encryption.is_encrypted_envelope(ciphertext):
            raise ValueError("Message wasn't encrypted, so it was not sent.")
        if ciphertext is None and media is None:
            raise ValueError("Nothing to send.")

        message = Message(
            id=uuid.uuid4(), thread_id=thread.id, sender_id=user.id,
            ciphertext=ciphertext, media_id=media.id if media else None, created_at=datetime.utcnow(),
        )
        db.add(message)
        if media:
            media.message_id = message.id
        thread.last_message_at = message.created_at
        db.commit()
        return {
            "type": "message",
            "id": str(message.id),
            "sender_id": str(user.id),
            "ciphertext": message.ciphertext,
            "media_id": str(message.media_id) if message.media_id else None,
            "media_info": _media_info(media),
            "created_at": message.created_at.isoformat(),
        }, str(other_id)


def _authorize_socket(thread_id: uuid.UUID, token: str) -> str | None:
    with SessionLocal() as db:
        user = user_from_token(db, token)
        if not user or user.status == UserStatus.banned:
            return None
        try:
            _own_thread(db, thread_id, user)
        except HTTPException:
            return None
        return str(user.id)


@router.websocket("/ws/{thread_id}")
async def dm_socket(websocket: WebSocket, thread_id: uuid.UUID):
    # No database session is held while the chat is open. Each one would tie
    # up a pooled connection, and a few idle chats would stall the whole app.
    await websocket.accept()
    try:
        first = json.loads(await asyncio.wait_for(websocket.receive_text(), AUTH_TIMEOUT_SECONDS))
        token = first["token"] if first.get("type") == "auth" else ""
        user_id = _authorize_socket(thread_id, str(token))
    except WebSocketDisconnect:
        return
    except Exception:
        user_id = None
    if not user_id:
        await websocket.close(code=4401)
        return

    live.add(thread_id, user_id, websocket)
    sent: list[float] = []
    try:
        await websocket.send_json({"type": "ready"})
        while True:
            raw = await websocket.receive_text()
            client_id = None
            try:
                if len(raw) > encryption.MAX_ENVELOPE_CHARS + 2_000:
                    raise ValueError("That message is too long.")
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError("Bad message.")
                client_id = data.get("client_id")
                now = time.monotonic()
                sent = [t for t in sent if now - t < 10]
                if len(sent) >= MAX_MESSAGES_PER_10_SECONDS:
                    raise ValueError("You're sending messages too quickly.")
                sent.append(now)
                event, other_id = _save_message(thread_id, token, data)
            except ValueError as exc:
                detail = "Bad message." if isinstance(exc, json.JSONDecodeError) else str(exc)
                await websocket.send_json({"type": "error", "client_id": client_id, "detail": detail})
                continue
            await websocket.send_json({
                "type": "ack", "client_id": client_id, "id": event["id"], "created_at": event["created_at"],
            })
            await live.push(thread_id, other_id, event)
    except WebSocketDisconnect:
        pass
    finally:
        live.remove(thread_id, user_id, websocket)

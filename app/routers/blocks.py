import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import and_, or_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.deps import get_db, get_current_user
from app.models.dm import DMThread
from app.models.post import Post
from app.models.report import Block
from app.models.user import User

router = APIRouter()


class BlockCreate(BaseModel):
    thread_id: Optional[uuid.UUID] = None
    post_id: Optional[uuid.UUID] = None


@router.post("")
async def block_user(payload: BlockCreate, db: Session = Depends(get_db), me: User = Depends(get_current_user)):
    target = None
    if payload.thread_id:
        thread = db.get(DMThread, payload.thread_id)
        if thread and me.id in (thread.user_a_id, thread.user_b_id):
            target = thread.user_b_id if thread.user_a_id == me.id else thread.user_a_id
    elif payload.post_id:
        post = db.get(Post, payload.post_id)
        target = post.author_id if post else None
    if target is None:
        raise HTTPException(status_code=404, detail="Nobody to block here.")
    if target == me.id:
        raise HTTPException(status_code=400, detail="You can't block yourself.")
    db.execute(
        insert(Block).values(id=uuid.uuid4(), blocker_id=me.id, blocked_id=target)
        .on_conflict_do_nothing(constraint="uq_blocks_pair")
    )
    db.commit()
    return {"message": "Blocked. You won't see each other any more."}


@router.get("")
async def list_blocks(db: Session = Depends(get_db), me: User = Depends(get_current_user)):
    result = []
    for b in db.query(Block).filter_by(blocker_id=me.id).order_by(Block.created_at.desc()).all():
        # Posts are anonymous, so only name people this user has chatted with.
        chatted = db.query(DMThread.id).filter(or_(
            and_(DMThread.user_a_id == me.id, DMThread.user_b_id == b.blocked_id),
            and_(DMThread.user_a_id == b.blocked_id, DMThread.user_b_id == me.id),
        )).first()
        other = db.get(User, b.blocked_id)
        result.append({
            "id": str(b.id),
            "handle": other.handle if chatted and other else None,
            "created_at": b.created_at,
        })
    return result


@router.delete("/{block_id}")
async def unblock(block_id: uuid.UUID, db: Session = Depends(get_db), me: User = Depends(get_current_user)):
    block = db.get(Block, block_id)
    if not block or block.blocker_id != me.id:
        raise HTTPException(status_code=404, detail="Not found.")
    db.delete(block)
    db.commit()
    return {"message": "Unblocked."}

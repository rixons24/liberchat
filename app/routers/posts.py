from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.deps import get_db, get_current_user
from app.core.rate_limit import limiter
from app.models.post import Post, PostStatus
from app.models.user import User, UserStatus
from app.schemas.post import AreaOut, PostCreate, PostOut, Tag
from app.services.blocks import hidden_user_ids
from app.services.post_rules import problem_with

router = APIRouter()


def _out(post: Post, viewer: User) -> PostOut:
    return PostOut(
        id=post.id, box_number=post.box_number, picture=post.picture, is_mine=post.author_id == viewer.id, body_text=post.body_text,
        intent_tags=post.intent_tags or [], location_label=post.location_label,
        created_at=post.created_at, expires_at=post.expires_at,
    )


def _visible(db: Session, current_user: User):
    query = (
        db.query(Post).join(User, User.id == Post.author_id)
        .filter(
            Post.status == PostStatus.active,
            Post.expires_at > datetime.utcnow(),
            User.status.notin_([UserStatus.banned, UserStatus.shadowbanned]) | (Post.author_id == current_user.id),
        )
    )
    hidden = hidden_user_ids(db, current_user.id)
    if hidden:
        query = query.filter(Post.author_id.notin_(hidden))
    return query


@router.get("/feed", response_model=list[PostOut])
async def get_feed(
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
    limit: int = Query(50, ge=1, le=100), tag: Tag | None = None,
    area: str | None = Query(None, max_length=120), mine: bool = False,
):
    query = _visible(db, current_user)
    if tag:
        query = query.filter(Post.intent_tags.contains([tag]))
    if area:
        query = query.filter(func.lower(Post.location_label) == area.strip().lower())
    if mine:
        query = query.filter(Post.author_id == current_user.id)
    return [_out(p, current_user) for p in query.order_by(Post.created_at.desc()).limit(limit).all()]


@router.get("/areas", response_model=list[AreaOut])
async def list_areas(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Areas that have a post up now, busiest first. "NUNGWI" and "Nungwi" count as one."""
    rows = (
        _visible(db, current_user).filter(Post.location_label.isnot(None), Post.location_label != "")
        .with_entities(func.max(Post.location_label), func.count())
        .group_by(func.lower(Post.location_label)).order_by(func.count().desc(), func.lower(Post.location_label))
        .limit(100).all()
    )
    return [AreaOut(name=name, count=count) for name, count in rows]


@router.post("/", response_model=PostOut)
@limiter.limit("10/hour")
async def create_post(
    request: Request, payload: PostCreate,
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    if current_user.status == UserStatus.suspended_dm:
        raise HTTPException(status_code=403, detail="Your account is under review, so you can't post right now.")
    problem = problem_with(payload.body_text) or problem_with(payload.location_label or "")
    if problem:
        raise HTTPException(status_code=400, detail=problem)
    post = Post(
        author_id=current_user.id, body_text=payload.body_text,
        intent_tags=payload.intent_tags, location_label=payload.location_label, picture=payload.picture,
    )
    db.add(post)
    db.commit()
    return _out(post, current_user)


@router.delete("/{post_id}")
async def delete_post(post_id: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    post = db.get(Post, post_id)
    if not post or post.author_id != current_user.id or post.status != PostStatus.active:
        raise HTTPException(status_code=404, detail="Post not found.")
    # Soft delete: conversations that started from this post stay open.
    post.status = PostStatus.deleted_by_author
    post.deleted_at = datetime.utcnow()
    db.commit()
    return {"message": "Post removed from feed."}

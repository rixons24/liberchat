import redis.asyncio as aioredis
from fastapi import Depends, HTTPException, Header
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.core.security import decode_access_token
from app.models.user import User, UserStatus
from app.models.admin import AdminUser

_redis_client = None


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_redis():
    global _redis_client
    if _redis_client is None:
        _redis_client = aioredis.from_url(settings.redis_url, decode_responses=False)
    return _redis_client


def _bearer(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Please log in.")
    return authorization.split(" ", 1)[1]


def user_from_token(db: Session, token: str) -> User | None:
    decoded = decode_access_token(token, expected_type="user")
    if not decoded:
        return None
    user_id, version = decoded
    user = db.get(User, user_id)
    if not user or user.token_version != version:
        return None
    return user


def get_current_user(authorization: str = Header(None), db: Session = Depends(get_db)) -> User:
    user = user_from_token(db, _bearer(authorization))
    if not user:
        raise HTTPException(status_code=401, detail="Your session has ended. Please log in again.")
    if user.status == UserStatus.banned:
        raise HTTPException(status_code=403, detail="This account has been banned.")
    return user


def get_current_moderator(authorization: str = Header(None), db: Session = Depends(get_db)) -> AdminUser:
    """
    Separate from get_current_user: only a token issued by /admin/login for
    an active row in admin_users is accepted.
    """
    decoded = decode_access_token(_bearer(authorization), expected_type="admin")
    admin = db.get(AdminUser, decoded[0]) if decoded else None
    if not admin or admin.token_version != decoded[1]:
        raise HTTPException(status_code=401, detail="Your admin session has ended. Please sign in again.")
    if not admin.is_active:
        raise HTTPException(status_code=403, detail="This admin account is disabled.")
    return admin

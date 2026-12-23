from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.deps import get_db, get_redis, get_current_moderator
from app.core.rate_limit import limiter
from app.core.security import create_access_token
from app.models.admin import AdminUser
from app.services import auth_service

router = APIRouter()


class AdminLoginRequest(BaseModel):
    username: str = Field(..., max_length=64)
    password: str = Field(..., max_length=128)


class AdminLoginResponse(BaseModel):
    admin_id: str
    username: str
    access_token: str
    token_type: str = "bearer"


class AdminCreateRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_.\-]+$")
    password: str = Field(..., min_length=12, max_length=128)


class AdminPasswordChange(BaseModel):
    current_password: str = Field(..., max_length=128)
    new_password: str = Field(..., min_length=12, max_length=128)


class AdminActive(BaseModel):
    is_active: bool


@router.post("/login", response_model=AdminLoginResponse)
@limiter.limit("10/minute")
async def admin_login(request: Request, payload: AdminLoginRequest, db: Session = Depends(get_db), redis=Depends(get_redis)):
    fails_key = f"admin_login_fails:{payload.username.lower()}"
    if int(await redis.get(fails_key) or 0) >= 10:
        raise HTTPException(status_code=429, detail="Too many attempts. Try again in 15 minutes.")

    admin = db.query(AdminUser).filter_by(username=payload.username).first()
    if not auth_service.verify_password_or_dummy(payload.password, admin.password_hash if admin else None):
        await redis.incr(fails_key)
        await redis.expire(fails_key, 900)
        raise HTTPException(status_code=401, detail="Invalid credentials.")
    if not admin.is_active:
        raise HTTPException(status_code=403, detail="Admin account disabled.")
    await redis.delete(fails_key)

    admin.last_login_at = datetime.utcnow()
    db.commit()
    return AdminLoginResponse(
        admin_id=str(admin.id), username=admin.username,
        access_token=create_access_token(str(admin.id), admin.token_version, token_type="admin"),
    )


@router.get("/list")
async def list_admins(db: Session = Depends(get_db), me: AdminUser = Depends(get_current_moderator)):
    return [
        {
            "id": str(a.id),
            "username": a.username,
            "is_active": a.is_active,
            "is_me": a.id == me.id,
            "created_at": a.created_at,
            "last_login_at": a.last_login_at,
        }
        for a in db.query(AdminUser).order_by(AdminUser.created_at.asc()).all()
    ]


# There is no public way to make the first admin. Use scripts/create_admin.py.
@router.post("/create")
async def create_admin(payload: AdminCreateRequest, db: Session = Depends(get_db), _me=Depends(get_current_moderator)):
    taken = db.query(AdminUser).filter(func.lower(AdminUser.username) == payload.username.lower()).first()
    if taken:
        raise HTTPException(status_code=400, detail="That username is already taken.")
    db.add(AdminUser(username=payload.username, password_hash=auth_service.hash_password(payload.password)))
    db.commit()
    return {"message": f"Admin account '{payload.username}' created."}


@router.post("/{admin_id}/active")
async def set_admin_active(
    admin_id: str, payload: AdminActive, db: Session = Depends(get_db), me: AdminUser = Depends(get_current_moderator),
):
    target = db.get(AdminUser, admin_id)
    if not target:
        raise HTTPException(status_code=404, detail="Admin not found.")
    if target.id == me.id:
        raise HTTPException(status_code=400, detail="You can't disable the account you're signed in with.")
    target.is_active = payload.is_active
    target.token_version += 1  # ends any session that account has open
    db.commit()
    return {"message": f"'{target.username}' is now {'active' if target.is_active else 'disabled'}."}


@router.post("/password", response_model=AdminLoginResponse)
@limiter.limit("5/minute")
async def change_password(
    request: Request, payload: AdminPasswordChange, db: Session = Depends(get_db),
    me: AdminUser = Depends(get_current_moderator),
):
    if not auth_service.verify_password(payload.current_password, me.password_hash):
        raise HTTPException(status_code=400, detail="Your current password is wrong.")
    me.password_hash = auth_service.hash_password(payload.new_password)
    me.token_version += 1
    db.commit()
    return AdminLoginResponse(
        admin_id=str(me.id), username=me.username,
        access_token=create_access_token(str(me.id), me.token_version, token_type="admin"),
    )

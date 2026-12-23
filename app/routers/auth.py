import json
import logging
from datetime import date, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.deps import get_db, get_redis, get_current_user
from app.core.rate_limit import limiter
from app.core.security import create_access_token
from app.models.user import User, UserStatus
from app.schemas.user import (
    LoginRequest, LoginResponse, OtpVerify, PasswordForgot, PasswordReset, SignupComplete, SignupStart,
)
from app.services import auth_service, sms

router = APIRouter()
log = logging.getLogger("liberchat.auth")


def _pending_key(phone_number: str) -> str:
    return f"pending_signup:{auth_service.hash_contact_ref(phone_number)}"


async def _reserve(redis, phone_number: str) -> None:
    try:
        await auth_service.reserve_send(redis, phone_number)
    except auth_service.TooManyCodes as exc:
        raise HTTPException(status_code=429, detail=str(exc))


@router.post("/signup/start")
@limiter.limit("5/minute")
async def signup_start(request: Request, payload: SignupStart, db: Session = Depends(get_db), redis=Depends(get_redis)):
    contact_hash = auth_service.hash_contact_ref(payload.phone_number)

    if auth_service.is_banned_contact_ref(db, contact_hash):
        raise HTTPException(status_code=400, detail="Unable to complete signup.")

    existing = db.query(User).filter_by(contact_ref_hash=contact_hash).first()
    if not existing and db.query(User).filter_by(handle=payload.handle).first():
        raise HTTPException(status_code=400, detail="Handle already taken.")

    await _reserve(redis, payload.phone_number)
    try:
        if existing:
            # Same answer as for a new number. Saying "already registered" here
            # would let anyone check whether a person they know uses the app.
            await sms.send(
                payload.phone_number,
                "You already have a LiberChat account. Log in, or use 'Forgot password' if you need a new one.",
            )
        else:
            await redis.set(
                _pending_key(payload.phone_number),
                json.dumps({
                    "handle": payload.handle,
                    "dob": payload.dob.isoformat(),
                    "password_hash": auth_service.hash_password(payload.password),
                }),
                ex=auth_service.CODE_TTL_SECONDS,
            )
            await auth_service.send_code(redis, payload.phone_number, "signup")
    except sms.SmsError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return {"message": "Code sent."}


@router.post("/signup/verify", response_model=SignupComplete)
@limiter.limit("10/minute")
async def signup_verify(request: Request, payload: OtpVerify, db: Session = Depends(get_db), redis=Depends(get_redis)):
    if not await auth_service.check_code(redis, payload.phone_number, "signup", payload.otp_code):
        raise HTTPException(status_code=400, detail="Invalid or expired code.")

    raw = await redis.get(_pending_key(payload.phone_number))
    if raw is None:
        raise HTTPException(status_code=400, detail="Signup session expired, please start again.")
    pending = json.loads(raw)

    now = datetime.utcnow()
    user = User(
        handle=pending["handle"],
        contact_ref_hash=auth_service.hash_contact_ref(payload.phone_number),
        dob_attested=datetime.combine(date.fromisoformat(pending["dob"]), datetime.min.time()),
        age_gate_accepted_at=now,
        phone_verified_at=now,
        password_hash=pending["password_hash"],
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="That handle was just taken. Please start again with another one.")
    await redis.delete(_pending_key(payload.phone_number))

    return SignupComplete(
        user_id=str(user.id), handle=user.handle, phone_verified=True,
        access_token=create_access_token(str(user.id), user.token_version),
    )


@router.post("/login", response_model=LoginResponse)
@limiter.limit("10/minute")
async def login(request: Request, payload: LoginRequest, db: Session = Depends(get_db), redis=Depends(get_redis)):
    contact_hash = auth_service.hash_contact_ref(payload.phone_number)

    # Per-account limit too, so guesses can't be spread over many addresses.
    fails_key = f"login_fails:{contact_hash}"
    if int(await redis.get(fails_key) or 0) >= 10:
        raise HTTPException(status_code=429, detail="Too many attempts. Try again in 15 minutes, or reset your password.")

    user = db.query(User).filter_by(contact_ref_hash=contact_hash).first()
    if not auth_service.verify_password_or_dummy(payload.password, user.password_hash if user else None):
        await redis.incr(fails_key)
        await redis.expire(fails_key, 900)
        raise HTTPException(status_code=401, detail="Invalid phone number or password.")
    await redis.delete(fails_key)

    if user.status == UserStatus.banned:
        raise HTTPException(status_code=403, detail="This account has been banned.")

    user.last_seen_at = datetime.utcnow()
    db.commit()
    return LoginResponse(
        user_id=str(user.id), handle=user.handle,
        access_token=create_access_token(str(user.id), user.token_version),
    )


@router.get("/me")
async def me(current_user: User = Depends(get_current_user)):
    return {"user_id": str(current_user.id), "handle": current_user.handle, "status": current_user.status}


async def _send_reset_code(redis, phone_number: str) -> None:
    try:
        await auth_service.send_code(redis, phone_number, "reset")
    except sms.SmsError:
        pass  # already logged by the SMS service


@router.post("/password/forgot")
@limiter.limit("5/minute")
async def password_forgot(
    request: Request, payload: PasswordForgot, background: BackgroundTasks,
    db: Session = Depends(get_db), redis=Depends(get_redis),
):
    await _reserve(redis, payload.phone_number)
    contact_hash = auth_service.hash_contact_ref(payload.phone_number)
    user = db.query(User).filter_by(contact_ref_hash=contact_hash).first()
    if user and user.status != UserStatus.banned:
        # Sent after the response, so its timing doesn't reveal the account.
        background.add_task(_send_reset_code, redis, payload.phone_number)
    return {"message": "If that number has an account, a code is on its way."}


@router.post("/password/reset", response_model=LoginResponse)
@limiter.limit("10/minute")
async def password_reset(request: Request, payload: PasswordReset, db: Session = Depends(get_db), redis=Depends(get_redis)):
    if not await auth_service.check_code(redis, payload.phone_number, "reset", payload.code):
        raise HTTPException(status_code=400, detail="Invalid or expired code.")
    contact_hash = auth_service.hash_contact_ref(payload.phone_number)
    user = db.query(User).filter_by(contact_ref_hash=contact_hash).first()
    if not user or user.status == UserStatus.banned:
        raise HTTPException(status_code=400, detail="Invalid or expired code.")

    user.password_hash = auth_service.hash_password(payload.new_password)
    user.token_version += 1  # signs out every existing session
    db.commit()
    await redis.delete(f"login_fails:{contact_hash}")
    return LoginResponse(
        user_id=str(user.id), handle=user.handle,
        access_token=create_access_token(str(user.id), user.token_version),
    )

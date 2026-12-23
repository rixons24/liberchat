from datetime import datetime, timedelta

from jose import jwt, JWTError

from app.config import settings


def create_access_token(subject_id: str, version: int = 0, token_type: str = "user") -> str:
    expire = datetime.utcnow() + timedelta(minutes=settings.jwt_expire_minutes)
    payload = {"sub": subject_id, "exp": expire, "typ": token_type, "ver": version}
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str, expected_type: str = "user") -> tuple[str, int] | None:
    """
    Returns (subject id, token version). The version must match the one on
    the account, so changing a password signs out every older session.
    """
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except JWTError:
        return None
    # A user token must never work as an admin token, or the reverse.
    if payload.get("typ") != expected_type or not payload.get("sub"):
        return None
    return payload["sub"], int(payload.get("ver", 0))

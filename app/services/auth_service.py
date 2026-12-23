import hashlib
import hmac
import re
import secrets

from passlib.context import CryptContext

from app.config import settings
from app.services import sms

pwd_context = CryptContext(schemes=["argon2"], deprecated="auto")

CODE_TTL_SECONDS = 10 * 60
CODE_MAX_ATTEMPTS = 5
CODE_RESEND_SECONDS = 30
CODE_MAX_SENDS_PER_HOUR = 5


class TooManyCodes(Exception):
    pass


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return pwd_context.verify(password, password_hash)


# Checked when an account doesn't exist, so a missing account takes as long
# to answer as a wrong password.
_DUMMY_HASH = pwd_context.hash("no-such-account")


def verify_password_or_dummy(password: str, password_hash: str | None) -> bool:
    ok = pwd_context.verify(password, password_hash or _DUMMY_HASH)
    return ok and password_hash is not None


def normalize_phone(value: str) -> str:
    """
    Every way of typing one number must give one result. Otherwise a banned
    number could return just by adding a space.
    """
    digits = re.sub(r"[\s().\-]", "", value or "")
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    elif digits.startswith("0"):
        digits = f"+{settings.default_country_code}{digits[1:]}"
    elif not digits.startswith("+"):
        digits = "+" + digits
    # +2550745... is a common slip: country code plus the local zero.
    trunk = f"+{settings.default_country_code}0"
    if digits.startswith(trunk):
        digits = f"+{settings.default_country_code}{digits[len(trunk):]}"
    if not re.fullmatch(r"\+[1-9]\d{7,14}", digits):
        raise ValueError("Enter a valid phone number, for example +255745000000.")
    return digits


def hash_contact_ref(value: str) -> str:
    """Salted hash of a phone number. The number itself is never stored."""
    return hmac.new(
        settings.contact_ref_salt.encode(), value.strip().lower().encode(), hashlib.sha256
    ).hexdigest()


async def reserve_send(redis, phone_number: str) -> None:
    """Limits texts per phone number, whichever address the request comes from."""
    ref = hash_contact_ref(phone_number)
    if not await redis.set(f"code_wait:{ref}", 1, ex=CODE_RESEND_SECONDS, nx=True):
        raise TooManyCodes("Please wait 30 seconds before asking for another code.")
    count = await redis.incr(f"code_sends:{ref}")
    if count == 1:
        await redis.expire(f"code_sends:{ref}", 3600)
    if count > CODE_MAX_SENDS_PER_HOUR:
        raise TooManyCodes("Too many codes requested for this number. Try again in an hour.")


async def send_code(redis, phone_number: str, purpose: str) -> None:
    """purpose is "signup" or "reset". A code for one can't be used for the other."""
    code = f"{secrets.randbelow(1_000_000):06d}"
    key = f"code:{purpose}:{hash_contact_ref(phone_number)}"
    await redis.delete(f"{key}:tries")
    await redis.set(key, code, ex=CODE_TTL_SECONDS)
    try:
        await sms.send(phone_number, f"Your LiberChat code is {code}. Don't share it with anyone.")
    except sms.SmsError:
        await redis.delete(key)
        raise


async def check_code(redis, phone_number: str, purpose: str, code: str) -> bool:
    key = f"code:{purpose}:{hash_contact_ref(phone_number)}"
    tries = await redis.incr(f"{key}:tries")
    await redis.expire(f"{key}:tries", CODE_TTL_SECONDS)
    if tries > CODE_MAX_ATTEMPTS:
        await redis.delete(key)
        return False
    stored = await redis.get(key)
    if stored is None or not secrets.compare_digest(stored, code.strip().encode()):
        return False
    await redis.delete(key, f"{key}:tries")
    return True


def is_banned_contact_ref(db, contact_ref_hash: str) -> bool:
    from app.models.banned_contact import BannedContact
    return db.query(BannedContact).filter_by(contact_ref_hash=contact_ref_hash).first() is not None

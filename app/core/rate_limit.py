from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.config import settings


def client_ip(request: Request) -> str:
    """
    Render sits behind Cloudflare, so the socket address belongs to a proxy
    that every visitor shares. Cloudflare overwrites CF-Connecting-IP with
    the real visitor address, so a caller can't choose their own value.
    """
    return request.headers.get("cf-connecting-ip") or get_remote_address(request)


limiter = Limiter(key_func=client_ip, storage_uri=settings.redis_url)

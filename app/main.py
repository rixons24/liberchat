import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded

from app.config import DEFAULT_CONTACT_SALT, DEFAULT_JWT_SECRET, settings
from app.core.rate_limit import limiter
from app.routers import admin_auth, auth, blocks, dm, media, moderation, posts, reports
from app.services import media_pipeline, sms
from app.workers.cleanup import start_background_workers

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("liberchat")


def _check_secrets() -> None:
    # RENDER is set on every Render service. The dev defaults are public in
    # the repo, so running with them would let anyone forge a login.
    if os.getenv("RENDER") and (
        settings.jwt_secret == DEFAULT_JWT_SECRET or settings.contact_ref_salt == DEFAULT_CONTACT_SALT
    ):
        raise RuntimeError("Set JWT_SECRET and CONTACT_REF_SALT before running in production.")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _check_secrets()
    if not sms.is_configured():
        log.warning("No SMS provider set: codes are written to this log. Testing only.")
    worker = start_background_workers()
    yield
    worker.cancel()


app = FastAPI(title="LiberChat API", lifespan=lifespan)
app.state.limiter = limiter


@app.exception_handler(RateLimitExceeded)
async def too_many_requests(_request: Request, _exc: RateLimitExceeded):
    return JSONResponse(status_code=429, content={"detail": "Too many attempts. Please wait a moment and try again."})


@app.middleware("http")
async def readable_errors(request: Request, call_next):
    """
    Must sit inside the CORS middleware (added first = inside). Otherwise a
    crash has no CORS headers and the browser only reports "Failed to fetch".
    """
    try:
        return await call_next(request)
    except Exception:
        log.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(status_code=500, content={"detail": "Something went wrong on our side. Please try again."})


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)

# The schema is managed by Alembic. Run `alembic upgrade head` before starting.
app.include_router(auth.router, prefix="/auth", tags=["auth"])
app.include_router(posts.router, prefix="/posts", tags=["posts"])
app.include_router(dm.router, prefix="/dm", tags=["dm"])
app.include_router(media.router, prefix="/media", tags=["media"])
app.include_router(reports.router, prefix="/reports", tags=["reports"])
app.include_router(blocks.router, prefix="/blocks", tags=["blocks"])
app.include_router(moderation.router, prefix="/mod", tags=["moderation"])
app.include_router(admin_auth.router, prefix="/admin", tags=["admin"])


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/client-config")
async def client_config():
    return {
        "media_types": [t.value for t in media_pipeline.allowed_types()],
        "sms_test_mode": not sms.is_configured(),
    }

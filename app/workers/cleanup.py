"""Background jobs, run once a minute. Each one is safe to repeat."""

import asyncio
import logging
from datetime import datetime

from app.database import SessionLocal
from app.models.post import Post, PostStatus
from app.services import media_pipeline

log = logging.getLogger("liberchat.cleanup")


async def expire_posts(db) -> None:
    db.query(Post).filter(
        Post.status == PostStatus.active, Post.expires_at < datetime.utcnow()
    ).update({"status": PostStatus.expired}, synchronize_session=False)
    db.commit()


async def run_forever() -> None:
    while True:
        for job in (expire_posts, media_pipeline.sweep_abandoned_sessions):
            try:
                with SessionLocal() as db:
                    await job(db)
            except Exception:
                # One failure (a database restart, say) must not end the loop.
                log.exception("Clean-up job %s failed. It will run again in a minute.", job.__name__)
        await asyncio.sleep(60)


def start_background_workers() -> asyncio.Task:
    return asyncio.create_task(run_forever())

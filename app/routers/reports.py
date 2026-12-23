from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.deps import get_db, get_current_user
from app.core.rate_limit import limiter
from app.models.dm import DMThread, Message
from app.models.media import Media, MediaLifecycleStatus
from app.models.post import Post
from app.models.report import MessageReport, Report, ReportStatus, TIER_1_REASONS
from app.models.user import User, UserStatus
from app.schemas.report import ReportCreate

router = APIRouter()

REPEAT_REPORT_THRESHOLD = 3
REPEAT_REPORT_WINDOW_HOURS = 72


@router.post("/file")
@limiter.limit("20/hour")
async def file_report(
    request: Request, payload: ReportCreate,
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    # Who is being reported comes from the post or chat, never from the caller.
    # Otherwise anyone could get a stranger suspended.
    thread = None
    if payload.thread_id:
        thread = db.get(DMThread, payload.thread_id)
        if not thread or current_user.id not in (thread.user_a_id, thread.user_b_id):
            raise HTTPException(status_code=404, detail="Conversation not found.")
        reported_id = thread.user_b_id if thread.user_a_id == current_user.id else thread.user_a_id
    else:
        post = db.get(Post, payload.post_id)
        if not post:
            raise HTTPException(status_code=404, detail="Post not found.")
        reported_id = post.author_id
    if reported_id == current_user.id:
        raise HTTPException(status_code=400, detail="You can't report yourself.")

    already = db.query(Report).filter(
        Report.reporter_id == current_user.id, Report.post_id == payload.post_id,
        Report.thread_id == payload.thread_id, Report.reason == payload.reason,
        Report.status != ReportStatus.resolved,
    ).first()
    if already:
        return {"message": "You've already reported this. It's in the review queue.", "report_id": str(already.id)}

    tier_1 = payload.reason in TIER_1_REASONS
    report = Report(
        reporter_id=current_user.id, reported_user_id=reported_id,
        post_id=payload.post_id, thread_id=payload.thread_id,
        reason=payload.reason, detail_text=payload.detail_text,
        status=ReportStatus.under_review if tier_1 else ReportStatus.open,
    )
    db.add(report)
    db.flush()

    if thread:
        thread.blocked = True  # nobody can send here until it's reviewed
        messages = db.query(Message).filter_by(thread_id=thread.id).all()
        for m in messages:
            m.held_for_report = True
        db.add(MessageReport(
            report_id=report.id, thread_id=thread.id,
            reported_message_ids=[m.id for m in messages],
            thread_snapshot={"messages": [s.model_dump() for s in payload.snapshot]},
        ))
        # Keep every file that hasn't been deleted yet, opened or not.
        media_ids = [m.media_id for m in messages if m.media_id]
        if media_ids:
            for item in db.query(Media).filter(
                Media.id.in_(media_ids), Media.lifecycle_status != MediaLifecycleStatus.consumed,
            ):
                item.held_for_report = True
                item.lifecycle_status = MediaLifecycleStatus.held_for_report

    reported = db.get(User, reported_id)
    recent = db.query(func.count(func.distinct(Report.reporter_id))).filter(
        Report.reported_user_id == reported_id,
        Report.created_at >= datetime.utcnow() - timedelta(hours=REPEAT_REPORT_WINDOW_HOURS),
    ).scalar()
    if (tier_1 or recent >= REPEAT_REPORT_THRESHOLD) and reported.status == UserStatus.active:
        reported.status = UserStatus.suspended_dm
    reported.report_count = (reported.report_count or 0) + 1

    db.commit()
    return {"message": "Report filed.", "report_id": str(report.id)}

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.deps import get_db, get_current_moderator
from app.models.banned_contact import BannedContact
from app.models.dm import DMThread, Message
from app.models.media import Media, MediaLifecycleStatus
from app.models.post import Post, PostStatus
from app.models.report import (
    Block, MessageReport, Report, ReportStatus, ThreadRead, TIER_1_REASONS, TIER_2_REASONS,
)
from app.models.user import User, UserStatus
from app.schemas.moderation import EvidenceFiled, ModerationAction, UserBanRequest
from app.services import media_pipeline
from app.services.csam_response import EvidenceRecord, record_reported_case
from app.services.encryption import IdentityKey

router = APIRouter(dependencies=[Depends(get_current_moderator)])

STRIKES_BEFORE_BAN = 3


def _severity_rank(reason):
    return 0 if reason in TIER_1_REASONS else 1 if reason in TIER_2_REASONS else 2


def _ban(db: Session, user: User, reason: str, mod_id) -> None:
    user.status = UserStatus.banned
    user.token_version += 1
    db.execute(
        insert(BannedContact).values(
            id=uuid.uuid4(), contact_ref_hash=user.contact_ref_hash, reason=reason,
            banned_at=datetime.utcnow(), banned_by_mod_id=mod_id,
        ).on_conflict_do_nothing(index_elements=["contact_ref_hash"])
    )


@router.get("/audit")
async def get_audit_log(db: Session = Depends(get_db)):
    return db.query(Report).filter(Report.status == ReportStatus.resolved).order_by(Report.resolved_at.desc()).limit(500).all()


@router.get("/queue")
async def get_queue(db: Session = Depends(get_db)):
    reports = db.query(Report).filter(Report.status != ReportStatus.resolved).all()
    reports.sort(key=lambda r: (_severity_rank(r.reason), r.created_at))
    return reports


@router.get("/case/{report_id}")
async def get_case(report_id: uuid.UUID, db: Session = Depends(get_db)):
    report = db.get(Report, report_id)
    if not report:
        raise HTTPException(status_code=404, detail="Report not found.")
    user = db.get(User, report.reported_user_id)
    post = db.get(Post, report.post_id) if report.post_id else None
    evidence = db.query(MessageReport).filter_by(report_id=report.id).first()
    held = 0
    if report.thread_id:
        held = db.query(Media).join(Message, Message.media_id == Media.id).filter(
            Message.thread_id == report.thread_id, Media.held_for_report.is_(True)
        ).count()
    return {
        "report": report,
        "reported_user": {
            "id": str(user.id), "handle": user.handle, "created_at": user.created_at,
            "strikes": user.strikes, "status": user.status,
        },
        "post": {
            "body_text": post.body_text, "location_label": post.location_label,
            "intent_tags": post.intent_tags, "status": post.status,
        } if post else None,
        "conversation": (evidence.thread_snapshot or {}).get("messages", []) if evidence else None,
        "held_media_count": held,
        "prior_reports_against_user": db.query(Report).filter(
            Report.reported_user_id == user.id, Report.id != report.id).count(),
        "prior_reports_filed_by_this_reporter": db.query(Report).filter(
            Report.reporter_id == report.reporter_id, Report.id != report.id).count(),
    }


async def _release_held_media(db: Session, report: Report) -> None:
    """Deletes files kept for this case, once no other open case needs them."""
    if not report.thread_id:
        return
    still_needed = db.query(Report.id).filter(
        Report.thread_id == report.thread_id, Report.status != ReportStatus.resolved,
    ).first() or db.query(Report.id).filter(
        Report.thread_id == report.thread_id, Report.mod_action == "remove_ban_and_report_ncmec",
    ).first()
    if still_needed:
        return
    for media in db.query(Media).join(Message, Message.media_id == Media.id).filter(
        Message.thread_id == report.thread_id, Media.held_for_report.is_(True),
        Media.lifecycle_status != MediaLifecycleStatus.consumed,
    ).all():
        await media_pipeline.delete_media(db, media)


@router.post("/case/{report_id}/action")
async def take_action(
    report_id: uuid.UUID, payload: ModerationAction,
    db: Session = Depends(get_db), mod=Depends(get_current_moderator),
):
    report = db.get(Report, report_id)
    if not report:
        raise HTTPException(status_code=404, detail="Report not found.")
    if report.status == ReportStatus.resolved:
        raise HTTPException(status_code=409, detail="Someone has already closed this case.")
    user = db.get(User, report.reported_user_id)

    if payload.action != "dismiss" and report.post_id:
        post = db.get(Post, report.post_id)
        if post:
            post.status = PostStatus.removed_by_mod
            post.deleted_at = datetime.utcnow()
    # A reported conversation is already frozen, and stays that way.

    if payload.action == "remove_and_strike":
        user.strikes = (user.strikes or 0) + 1
        if user.strikes >= STRIKES_BEFORE_BAN:
            _ban(db, user, f"{STRIKES_BEFORE_BAN} strikes, last from report {report.id}", mod.id)
    elif payload.action == "remove_and_ban":
        _ban(db, user, f"Report {report.id}: {payload.note[:200]}", mod.id)
    elif payload.action == "remove_ban_and_report_ncmec":
        _ban(db, user, f"Child safety, report {report.id}", mod.id)
        record_reported_case(db, report)

    report.status = ReportStatus.resolved
    report.resolved_at = datetime.utcnow()
    report.mod_action = payload.action
    report.mod_note = payload.note
    report.mod_id = mod.id
    db.flush()

    # Reports suspend people automatically, so closing the last one has to
    # lift it. Otherwise a false report would silence someone for good.
    if user.status == UserStatus.suspended_dm:
        still_open = db.query(Report.id).filter(
            Report.reported_user_id == user.id, Report.status != ReportStatus.resolved,
        ).first()
        flagged_upload = db.query(EvidenceRecord.id).filter_by(
            uploader_user_id=user.id, ncmec_report_status="pending").first()
        if not still_open and not flagged_upload:
            user.status = UserStatus.active
    db.commit()

    await _release_held_media(db, report)
    return {"message": "Case closed.", "action": payload.action}


@router.get("/evidence")
async def list_evidence(db: Session = Depends(get_db)):
    """Cases a person must report to the authorities. Nothing is sent automatically."""
    result = []
    for e in db.query(EvidenceRecord).order_by(EvidenceRecord.created_at.desc()).all():
        user = db.get(User, e.uploader_user_id) if e.uploader_user_id else None
        result.append({
            "id": str(e.id), "source": e.source_type, "reference_id": str(e.reference_id),
            "handle": user.handle if user else None, "summary": e.scan_result_summary,
            "status": e.ncmec_report_status, "filed_reference": e.ncmec_report_id,
            "created_at": e.created_at, "filed_at": e.filed_at,
        })
    return result


@router.post("/evidence/{evidence_id}/filed")
async def mark_filed(evidence_id: uuid.UUID, payload: EvidenceFiled, db: Session = Depends(get_db)):
    record = db.get(EvidenceRecord, evidence_id)
    if not record:
        raise HTTPException(status_code=404, detail="Not found.")
    record.ncmec_report_status = "filed"
    record.ncmec_report_id = payload.reference
    record.filed_at = datetime.utcnow()
    db.commit()
    return {"message": "Marked as filed."}


@router.get("/users")
async def list_users(
    db: Session = Depends(get_db), limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0),
):
    users = db.query(User).order_by(User.created_at.desc()).limit(limit).offset(offset).all()
    return {
        "total": db.query(User).count(),
        "users": [
            {
                "id": str(u.id), "handle": u.handle, "status": u.status, "created_at": u.created_at,
                "strikes": u.strikes, "report_count": u.report_count,
            }
            for u in users
        ],
    }


@router.post("/users/{user_id}/ban")
async def ban_user(
    user_id: uuid.UUID, payload: UserBanRequest, db: Session = Depends(get_db), mod=Depends(get_current_moderator),
):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    if user.status == UserStatus.banned:
        raise HTTPException(status_code=400, detail="User is already banned.")
    _ban(db, user, f"Direct admin ban: {payload.note[:200]}", mod.id)
    db.commit()
    return {"message": f"User '{user.handle}' banned."}


@router.delete("/users/{user_id}")
async def delete_user(user_id: uuid.UUID, db: Session = Depends(get_db)):
    """
    Permanently removes an account and everything tied to it. This does not
    block the phone number, so use ban for abuse and delete for clean-up.
    """
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    thread_ids = [t for (t,) in db.query(DMThread.id).filter(
        or_(DMThread.user_a_id == user.id, DMThread.user_b_id == user.id))]
    post_ids = [p for (p,) in db.query(Post.id).filter_by(author_id=user.id)]
    related = db.query(Report).filter(or_(
        Report.reporter_id == user.id, Report.reported_user_id == user.id,
        Report.thread_id.in_(thread_ids), Report.post_id.in_(post_ids),
    )).all()

    # Deleting an account must never be a way to lose evidence.
    if any(r.status != ReportStatus.resolved for r in related):
        raise HTTPException(status_code=409, detail="This account has an open report. Close the case first, or ban instead.")
    if (
        db.query(EvidenceRecord.id).filter_by(uploader_user_id=user.id).first()
        or any(r.mod_action == "remove_ban_and_report_ncmec" for r in related)
    ):
        raise HTTPException(status_code=409, detail="This account is linked to a case for the authorities, so its records must be kept.")

    media = db.query(Media).outerjoin(Message, Message.media_id == Media.id).filter(
        or_(Media.uploader_id == user.id, Message.thread_id.in_(thread_ids))).all()
    for item in media:
        if item.lifecycle_status != MediaLifecycleStatus.consumed:
            await media_pipeline.delete_media(db, item)
    media_ids = [m.id for m in media]
    report_ids = [r.id for r in related]

    def drop(model, *where):
        db.query(model).filter(*where).delete(synchronize_session=False)

    drop(MessageReport, or_(MessageReport.report_id.in_(report_ids), MessageReport.thread_id.in_(thread_ids)))
    drop(Report, Report.id.in_(report_ids))
    drop(Message, Message.thread_id.in_(thread_ids))
    drop(Media, Media.id.in_(media_ids))
    drop(ThreadRead, or_(ThreadRead.thread_id.in_(thread_ids), ThreadRead.user_id == user.id))
    drop(DMThread, DMThread.id.in_(thread_ids))
    # Other people's chats can point at this user's posts only through the
    # threads removed above, so the posts are free to go now.
    drop(Post, Post.author_id == user.id)
    drop(Block, or_(Block.blocker_id == user.id, Block.blocked_id == user.id))
    drop(IdentityKey, IdentityKey.user_id == user.id)
    handle = user.handle
    db.delete(user)
    db.commit()
    return {"message": f"User '{handle}' permanently deleted."}

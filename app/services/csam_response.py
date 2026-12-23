"""
Handles the most serious cases, apart from everyday moderation code.

Nothing here files a report with an authority by itself. It keeps the
evidence, suspends the account and puts the case in the admin console's
Urgent tab, where a person files it (for example at report.cybertip.org) and
records the reference number.
"""

import logging
import uuid
from datetime import datetime

from sqlalchemy import Column, String, DateTime, Text, ForeignKey
from sqlalchemy.dialects.postgresql import UUID

from app.database import Base
from app.models.user import User, UserStatus

log = logging.getLogger("liberchat.compliance")


class EvidenceRecord(Base):
    """Never removed by the clean-up jobs that delete viewed media."""
    __tablename__ = "evidence_records"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_type = Column(String(32), nullable=False)  # "media_upload_scan" | "user_report"
    reference_id = Column(UUID(as_uuid=True), nullable=False)  # media.id or report.id

    uploader_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    storage_key = Column(String(256), nullable=True)

    scan_provider = Column(String(32), nullable=True)
    scan_result_summary = Column(Text, nullable=True)

    ncmec_report_status = Column(String(32), default="pending")  # pending | filed
    ncmec_report_id = Column(String(128), nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    filed_at = Column(DateTime, nullable=True)


def record_flagged_upload(db, media, scan_result, evidence_key: str) -> None:
    db.add(EvidenceRecord(
        source_type="media_upload_scan", reference_id=media.id, uploader_user_id=media.uploader_id,
        storage_key=evidence_key, scan_provider=media.scan_provider, scan_result_summary=str(scan_result),
    ))
    uploader = db.get(User, media.uploader_id) if media.uploader_id else None
    if uploader and uploader.status != UserStatus.banned:
        uploader.status = UserStatus.suspended_dm
    db.commit()
    log.critical("URGENT: flagged upload %s needs review in the admin console.", media.id)


def record_reported_case(db, report) -> None:
    """The caller commits."""
    db.add(EvidenceRecord(
        source_type="user_report", reference_id=report.id, uploader_user_id=report.reported_user_id,
        scan_result_summary=f"User report: {report.reason.value} - {report.detail_text or ''}",
    ))
    log.critical("URGENT: report %s needs filing with the authorities. See the admin console.", report.id)

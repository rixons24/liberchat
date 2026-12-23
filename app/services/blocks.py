from sqlalchemy import and_, or_

from app.models.report import Block


def is_blocked_between(db, user_1, user_2) -> bool:
    """True if either one has blocked the other."""
    return db.query(Block.id).filter(or_(
        and_(Block.blocker_id == user_1, Block.blocked_id == user_2),
        and_(Block.blocker_id == user_2, Block.blocked_id == user_1),
    )).first() is not None


def hidden_user_ids(db, user_id) -> set:
    """Everyone this user has blocked, plus everyone who has blocked them."""
    rows = db.query(Block.blocker_id, Block.blocked_id).filter(
        or_(Block.blocker_id == user_id, Block.blocked_id == user_id)
    ).all()
    return {b if a == user_id else a for a, b in rows}

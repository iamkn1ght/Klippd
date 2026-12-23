"""User reviews: who may submit, moderation, the public list and its cache."""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import utcnow
from ..errors import ApiError, bad_request, not_found
from ..models import AuditLog, Review, User

# An export of a clip or a pack is the proof a user has used the tool.
EXPORT_ACTIONS = ("clip.exported", "project.exported")
STATUSES = ("pending", "approved", "rejected")
PUBLIC_CACHE_TTL_SECONDS = 60
PUBLIC_LIMIT = 50

_cache: dict[str, Any] = {"expires": 0.0, "rows": []}


def clear_public_cache() -> None:
    _cache["expires"] = 0.0
    _cache["rows"] = []


def _clean(value: str | None) -> str | None:
    """Plain text only: drop control characters and trim spaces."""
    if value is None:
        return None
    cleaned = "".join(ch for ch in value if ch == "\n" or ord(ch) >= 32).strip()
    return cleaned or None


def has_exported_clip(db: Session, user_id: str) -> bool:
    row = db.scalar(
        select(AuditLog.id)
        .where(AuditLog.actor_user_id == user_id, AuditLog.action.in_(EXPORT_ACTIONS))
        .limit(1)
    )
    return row is not None


def get_my_review(db: Session, user_id: str) -> Review | None:
    return db.scalar(select(Review).where(Review.user_id == user_id))


def serialize_review(review: Review) -> dict[str, Any]:
    return {
        "id": review.id,
        "name": review.name,
        "descriptor": review.descriptor,
        "rating": review.rating,
        "text": review.text,
        "consent_publish": review.consent_publish,
        "consent_show_name": review.consent_show_name,
        "status": review.status,
        "created_at": review.created_at,
        "updated_at": review.updated_at,
    }


def serialize_public(review: Review) -> dict[str, Any]:
    return {
        "id": review.id,
        "name": review.name if review.consent_show_name else None,
        "descriptor": review.descriptor,
        "rating": review.rating,
        "text": review.text,
        "created_at": review.created_at,
    }


def submit_review(db: Session, user: User, payload) -> Review:
    if not payload.consent_publish:
        raise bad_request(
            "consent_required",
            "Tick the box to allow Klippd to publish your review on the site.",
        )
    if not has_exported_clip(db, user.id):
        raise ApiError(
            403,
            "export_required",
            "You can write a review after you export your first clip.",
        )
    review = get_my_review(db, user.id)
    if review is None:
        review = Review(user_id=user.id, status="pending")
        db.add(review)
    review.name = _clean(payload.name) or "Klippd user"
    review.descriptor = _clean(payload.descriptor) or None
    review.rating = payload.rating
    review.text = _clean(payload.text) or ""
    review.consent_publish = bool(payload.consent_publish)
    review.consent_show_name = bool(payload.consent_show_name)
    # A new or edited review waits for a person again.
    review.status = "pending"
    review.decided_by = None
    review.decided_at = None
    db.commit()
    db.refresh(review)
    clear_public_cache()
    return review


def delete_my_review(db: Session, user: User) -> None:
    review = get_my_review(db, user.id)
    if review is None:
        raise not_found("Review")
    db.delete(review)
    db.commit()
    clear_public_cache()


def public_reviews(db: Session) -> list[dict[str, Any]]:
    """Approved reviews that consent to publish. Cached for a short time."""
    now = time.monotonic()
    if now < _cache["expires"]:
        return _cache["rows"]
    rows = list(
        db.scalars(
            select(Review)
            .where(Review.status == "approved", Review.consent_publish.is_(True))
            .order_by(Review.created_at.desc())
            .limit(PUBLIC_LIMIT)
        )
    )
    result = [serialize_public(row) for row in rows]
    _cache["rows"] = result
    _cache["expires"] = now + PUBLIC_CACHE_TTL_SECONDS
    return result


def list_for_admin(
    db: Session, *, status: str | None = None, limit: int = 100
) -> list[dict[str, Any]]:
    statement = select(Review)
    if status:
        statement = statement.where(Review.status == status)
    rows = list(db.scalars(statement.order_by(Review.created_at.desc()).limit(max(1, min(limit, 200)))))
    staff_ids = {row.decided_by for row in rows if row.decided_by}
    staff_names: dict[str, str] = {}
    if staff_ids:
        for user in db.scalars(select(User).where(User.id.in_(staff_ids))):
            staff_names[user.id] = user.display_name
    result = []
    for row in rows:
        owner = db.get(User, row.user_id)
        data = serialize_admin(db, row)
        data["user_email"] = owner.email if owner else None
        data["decided_by_name"] = staff_names.get(row.decided_by or "")
        result.append(data)
    return result


def serialize_admin(db: Session, review: Review) -> dict[str, Any]:
    data = serialize_review(review)
    data.update(
        {
            "user_id": review.user_id,
            "user_email": None,
            "decided_by": review.decided_by,
            "decided_by_name": None,
            "decided_at": review.decided_at,
        }
    )
    return data


def moderate(db: Session, review_id: str, staff: User, status: str) -> dict[str, Any]:
    review = db.get(Review, review_id)
    if review is None:
        raise not_found("Review")
    if status not in ("approved", "rejected"):
        raise bad_request("bad_status", "Choose approved or rejected.")
    old = review.status
    if old != status:
        review.status = status
        review.decided_by = staff.id
        review.decided_at = utcnow()
        audit.record(
            db,
            workspace_id=None,
            actor_user_id=staff.id,
            action=f"review.{status}",
            resource_type="review",
            resource_id=review.id,
            metadata={"from": old, "to": status, "reviewer_user_id": review.user_id},
        )
        db.commit()
        clear_public_cache()
    owner = db.get(User, review.user_id)
    data = serialize_admin(db, review)
    data["user_email"] = owner.email if owner else None
    data["decided_by_name"] = staff.display_name if review.decided_by == staff.id else None
    return data

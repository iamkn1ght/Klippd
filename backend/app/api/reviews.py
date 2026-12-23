"""User reviews: own review, the cached public list and staff moderation."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import current_staff, current_user
from ..models import User
from ..schemas import (
    AdminReviewOut,
    AdminReviewPatchIn,
    PublicReviewOut,
    ReviewIn,
    ReviewMineOut,
    ReviewOut,
)
from ..services import reviews as review_service

router = APIRouter()


@router.get("/reviews/public", response_model=list[PublicReviewOut])
def public_reviews(response: Response, db: Session = Depends(get_db)) -> list[PublicReviewOut]:
    rows = review_service.public_reviews(db)
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=300"
    return [PublicReviewOut(**row) for row in rows]


@router.get("/reviews/mine", response_model=ReviewMineOut)
def my_review(user: User = Depends(current_user), db: Session = Depends(get_db)) -> ReviewMineOut:
    review = review_service.get_my_review(db, user.id)
    return ReviewMineOut(
        eligible=review_service.has_exported_clip(db, user.id),
        review=ReviewOut(**review_service.serialize_review(review)) if review else None,
    )


@router.post("/reviews", response_model=ReviewOut, status_code=201)
def submit_review(
    payload: ReviewIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ReviewOut:
    review = review_service.submit_review(db, user, payload)
    return ReviewOut(**review_service.serialize_review(review))


@router.delete("/reviews/mine")
def delete_my_review(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    review_service.delete_my_review(db, user)
    return {"deleted": True}


@router.get("/admin/reviews", response_model=list[AdminReviewOut])
def admin_reviews(
    status: str | None = Query(default=None, max_length=20),
    limit: int = Query(default=100, ge=1, le=200),
    _: User = Depends(current_staff),
    db: Session = Depends(get_db),
) -> list[AdminReviewOut]:
    rows = review_service.list_for_admin(db, status=status, limit=limit)
    return [AdminReviewOut(**row) for row in rows]


@router.patch("/admin/reviews/{review_id}", response_model=AdminReviewOut)
def admin_moderate_review(
    review_id: str,
    payload: AdminReviewPatchIn,
    staff: User = Depends(current_staff),
    db: Session = Depends(get_db),
) -> AdminReviewOut:
    data = review_service.moderate(db, review_id, staff, payload.status)
    return AdminReviewOut(**data)

"""Clip quality evaluation set and the usable-clip measure."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import not_found
from ..models import EvaluationItem, EvaluationRating, User
from ..schemas import EvaluationItemOut, EvaluationSummaryOut


def list_items(db: Session, workspace_id: str) -> list[EvaluationItem]:
    return list(
        db.scalars(
            select(EvaluationItem)
            .where(EvaluationItem.workspace_id == workspace_id)
            .order_by(EvaluationItem.created_at.desc())
        )
    )


def get_item(db: Session, workspace_id: str, item_id: str) -> EvaluationItem:
    item = db.get(EvaluationItem, item_id)
    if item is None or item.workspace_id != workspace_id:
        raise not_found("Evaluation item")
    return item


def create_item(db: Session, workspace_id: str, data: dict) -> EvaluationItem:
    item = EvaluationItem(
        workspace_id=workspace_id,
        title=data["title"].strip(),
        source_url=data.get("source_url"),
        licensed_confirmed=bool(data.get("licensed_confirmed")),
        notes=data.get("notes"),
    )
    db.add(item)
    db.commit()
    return item


def delete_item(db: Session, item: EvaluationItem) -> None:
    for rating in db.scalars(select(EvaluationRating).where(EvaluationRating.evaluation_item_id == item.id)):
        db.delete(rating)
    db.delete(item)
    db.commit()


def rate(db: Session, item: EvaluationItem, user: User, *, usable: bool, clip_id: str | None, note: str | None) -> EvaluationRating:
    row = EvaluationRating(
        evaluation_item_id=item.id,
        workspace_id=item.workspace_id,
        clip_id=clip_id,
        user_id=user.id,
        usable=usable,
        note=note,
    )
    db.add(row)
    db.commit()
    return row


def item_out(db: Session, item: EvaluationItem) -> EvaluationItemOut:
    rows = list(db.scalars(select(EvaluationRating).where(EvaluationRating.evaluation_item_id == item.id)))
    usable = sum(1 for row in rows if row.usable)
    total = len(rows)
    return EvaluationItemOut(
        id=item.id,
        title=item.title,
        source_url=item.source_url,
        licensed_confirmed=item.licensed_confirmed,
        notes=item.notes,
        ratings=total,
        usable=usable,
        usable_percent=round(usable / total * 100, 1) if total else None,
        created_at=item.created_at,
    )


def summary(db: Session, workspace_id: str) -> EvaluationSummaryOut:
    items = list_items(db, workspace_id)
    rows = list(
        db.scalars(select(EvaluationRating).where(EvaluationRating.workspace_id == workspace_id))
    )
    usable = sum(1 for row in rows if row.usable)
    rated_items = len({row.evaluation_item_id for row in rows})
    return EvaluationSummaryOut(
        items=len(items),
        rated_items=rated_items,
        clips_rated=len({row.clip_id for row in rows if row.clip_id}),
        usable=usable,
        not_usable=len(rows) - usable,
        usable_percent=round(usable / len(rows) * 100, 1) if rows else None,
    )

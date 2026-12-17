"""Clip quality evaluation set."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import Principal, require_role
from ..schemas import (
    EvaluationItemIn,
    EvaluationItemOut,
    EvaluationRatingIn,
    EvaluationSummaryOut,
)
from ..services import quality as quality_service

router = APIRouter()


@router.get("/workspaces/{workspace_id}/evaluation", response_model=list[EvaluationItemOut])
def list_items(
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> list[EvaluationItemOut]:
    rows = quality_service.list_items(db, principal.workspace.id)
    return [quality_service.item_out(db, row) for row in rows]


@router.get("/workspaces/{workspace_id}/evaluation/summary", response_model=EvaluationSummaryOut)
def summary(
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> EvaluationSummaryOut:
    return quality_service.summary(db, principal.workspace.id)


@router.post("/workspaces/{workspace_id}/evaluation", response_model=EvaluationItemOut, status_code=201)
def create_item(
    payload: EvaluationItemIn,
    principal: Principal = Depends(require_role("editor")),
    db: Session = Depends(get_db),
) -> EvaluationItemOut:
    row = quality_service.create_item(db, principal.workspace.id, payload.model_dump())
    return quality_service.item_out(db, row)


@router.delete("/workspaces/{workspace_id}/evaluation/{item_id}", status_code=204)
def delete_item(
    item_id: str,
    principal: Principal = Depends(require_role("editor")),
    db: Session = Depends(get_db),
) -> None:
    row = quality_service.get_item(db, principal.workspace.id, item_id)
    quality_service.delete_item(db, row)


@router.post("/workspaces/{workspace_id}/evaluation/{item_id}/ratings", response_model=EvaluationItemOut, status_code=201)
def rate_item(
    item_id: str,
    payload: EvaluationRatingIn,
    principal: Principal = Depends(require_role("reviewer")),
    db: Session = Depends(get_db),
) -> EvaluationItemOut:
    item = quality_service.get_item(db, principal.workspace.id, item_id)
    quality_service.rate(
        db,
        item,
        principal.user,
        usable=payload.usable,
        clip_id=payload.clip_id,
        note=payload.note,
    )
    return quality_service.item_out(db, item)

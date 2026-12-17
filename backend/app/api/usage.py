"""Workspace usage summary: measured minutes for the current month."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import Principal, require_role
from ..services import usage as usage_service

router = APIRouter()


@router.get("/workspaces/{workspace_id}/usage")
def workspace_usage(
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> dict:
    return usage_service.summary(db, principal.workspace.id)

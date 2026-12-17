"""Submission and earnings endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import Principal, current_user, ensure_role, require_role, workspace_for
from ..models import Submission, User
from ..schemas import EarningsOut, SubmissionIn, SubmissionOut, SubmissionPatchIn
from ..services import earnings as earning_service

router = APIRouter()


@router.get("/workspaces/{workspace_id}/submissions", response_model=list[SubmissionOut])
def list_submissions(
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> list[SubmissionOut]:
    rows = earning_service.list_submissions(db, principal.workspace.id)
    return [earning_service.submission_out(db, row) for row in rows]


@router.post("/workspaces/{workspace_id}/submissions", response_model=SubmissionOut, status_code=201)
def create_submission(
    payload: SubmissionIn,
    principal: Principal = Depends(require_role("editor")),
    db: Session = Depends(get_db),
) -> SubmissionOut:
    row = earning_service.create_submission(db, principal.workspace.id, payload.model_dump())
    return earning_service.submission_out(db, row)


@router.patch("/submissions/{submission_id}", response_model=SubmissionOut)
def update_submission(
    submission_id: str,
    payload: SubmissionPatchIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SubmissionOut:
    from ..errors import not_found

    row: Submission | None = db.get(Submission, submission_id)
    if row is None:
        raise not_found("Submission")
    principal = workspace_for(db, user, row.workspace_id)
    ensure_role(principal, "editor")
    row = earning_service.update_submission(db, row, payload.model_dump(exclude_unset=True))
    return earning_service.submission_out(db, row)


@router.get("/workspaces/{workspace_id}/earnings", response_model=EarningsOut)
def earnings_summary(
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> EarningsOut:
    return earning_service.summary(db, principal.workspace.id)

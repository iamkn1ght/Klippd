"""Account and workspace privacy endpoints: export, purge, delete."""

from __future__ import annotations

import io
import json
from datetime import datetime

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db, utcnow
from ..deps import Principal, current_user, require_role
from ..errors import unprocessable
from ..models import Project, Review, User, Workspace, WorkspaceMember
from ..schemas import ConfirmIn, DeleteAccountIn
from ..security import verify_password
from ..services import privacy
from ..services.projects import get_project

router = APIRouter()


def _json_download(payload: dict, filename: str) -> StreamingResponse:
    buffer = io.StringIO()
    json.dump(payload, buffer, indent=2, default=str)
    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/workspaces/{workspace_id}/export")
def export_workspace(
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    payload = privacy.workspace_export(db, principal.workspace)
    audit.record(
        db,
        workspace_id=principal.workspace.id,
        actor_user_id=principal.user.id,
        action="workspace.exported",
        resource_type="workspace",
        resource_id=principal.workspace.id,
    )
    db.commit()
    stamp = utcnow().strftime("%Y%m%d-%H%M%S")
    return _json_download(payload, f"klippd-workspace-{stamp}.json")


@router.get("/account/export")
def export_account(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    memberships = list(db.scalars(select(WorkspaceMember).where(WorkspaceMember.user_id == user.id)))
    workspaces = []
    for membership in memberships:
        workspace = db.get(Workspace, membership.workspace_id)
        if workspace is None:
            continue
        workspaces.append(
            {
                "role": membership.role,
                "data": privacy.workspace_export(db, workspace),
            }
        )
    review = db.scalar(select(Review).where(Review.user_id == user.id))
    payload = {
        "export_format": "klippd-account-export-v1",
        "exported_at": utcnow().isoformat(),
        "account": {
            "id": user.id,
            "email": user.email,
            "display_name": user.display_name,
            "timezone": user.timezone,
            "created_at": user.created_at,
        },
        "reviews": [
            {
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
        ]
        if review
        else [],
        "workspaces": workspaces,
    }
    stamp = utcnow().strftime("%Y%m%d-%H%M%S")
    return _json_download(payload, f"klippd-account-{stamp}.json")


@router.post("/workspaces/{workspace_id}/projects/{project_id}/purge")
def purge_project(
    project_id: str,
    payload: ConfirmIn,
    principal: Principal = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> dict:
    project = get_project(db, principal.workspace.id, project_id)
    title = project.title
    result = privacy.purge_project(db, project)
    audit.record(
        db,
        workspace_id=principal.workspace.id,
        actor_user_id=principal.user.id,
        action="project.purged",
        resource_type="project",
        resource_id=project_id,
        metadata={"title": title, **result},
    )
    db.commit()
    return {"purged": True, "project_id": project_id, **result}


@router.post("/workspaces/{workspace_id}/purge")
def purge_workspace(
    payload: ConfirmIn,
    principal: Principal = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> dict:
    workspace = principal.workspace
    workspace_id = workspace.id
    result = privacy.purge_workspace(db, workspace)
    return {"purged": True, "workspace_id": workspace_id, **result}


@router.delete("/account")
def delete_account(
    payload: DeleteAccountIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    if not verify_password(payload.password, user.password_hash):
        raise unprocessable("password_mismatch", "The password is not correct.")
    owner_rows = list(
        db.scalars(
            select(WorkspaceMember).where(
                WorkspaceMember.user_id == user.id, WorkspaceMember.role == "owner"
            )
        )
    )
    for membership in owner_rows:
        others = list(
            db.scalars(
                select(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == membership.workspace_id,
                    WorkspaceMember.user_id != user.id,
                    WorkspaceMember.role == "owner",
                )
            )
        )
        if others:
            raise unprocessable(
                "shared_workspace",
                "Another owner shares this workspace. Remove yourself there first, "
                "or transfer ownership, before you delete the account.",
            )
    result = privacy.delete_account(db, user)
    return result


_ = (datetime, Project)

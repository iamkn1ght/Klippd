"""Clip review, editing, approval and publish preparation."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import Principal, current_user, ensure_role, workspace_for
from ..errors import not_found, unprocessable
from ..models import Clip, SocialConnection, User
from ..schemas import (
    ApproveIn,
    BulkClipActionIn,
    ClipOut,
    ClipPatchIn,
    PublishConfirmIn,
    PublishPreviewIn,
    PublishPreviewOut,
    RejectIn,
    SocialPostOut,
)
from ..services import clips as clip_service
from ..services import publishing, social
from ..services.utils import version_summary

router = APIRouter()


def _clip_scope(db: Session, user: User, clip_id: str, minimum: str = "editor") -> tuple[Clip, Principal]:
    clip = db.get(Clip, clip_id)
    if clip is None:
        raise not_found("Clip")
    principal = workspace_for(db, user, clip.workspace_id)
    ensure_role(principal, minimum)
    return clip, principal


@router.get("/clips/{clip_id}", response_model=ClipOut)
def get_clip(
    clip_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ClipOut:
    clip, _ = _clip_scope(db, user, clip_id, "viewer")
    return ClipOut.model_validate(clip)


@router.patch("/clips/{clip_id}", response_model=ClipOut)
def patch_clip(
    clip_id: str,
    payload: ClipPatchIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ClipOut:
    clip, principal = _clip_scope(db, user, clip_id, "editor")
    if clip.status == "published":
        raise unprocessable("clip_published", "A published clip cannot be edited. Create a new clip instead.")
    changes = payload.model_dump(exclude_none=True)
    clip = clip_service.update_clip(db, clip, principal.user, changes)
    return ClipOut.model_validate(clip)


@router.post("/clips/{clip_id}/approve", response_model=ClipOut)
def approve_clip(
    clip_id: str,
    payload: ApproveIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ClipOut:
    clip, principal = _clip_scope(db, user, clip_id, "reviewer")
    clip = clip_service.approve_clip(db, clip, principal.user, payload.note)
    return ClipOut.model_validate(clip)


@router.post("/clips/{clip_id}/reject", response_model=ClipOut)
def reject_clip(
    clip_id: str,
    payload: RejectIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ClipOut:
    clip, principal = _clip_scope(db, user, clip_id, "reviewer")
    clip = clip_service.reject_clip(db, clip, principal.user, payload.reason)
    return ClipOut.model_validate(clip)


@router.post("/clips/{clip_id}/revoke-approval", response_model=ClipOut)
def revoke_approval(
    clip_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ClipOut:
    clip, principal = _clip_scope(db, user, clip_id, "reviewer")
    clip = clip_service.revoke_approval(db, clip, principal.user)
    return ClipOut.model_validate(clip)


@router.post("/clips/{clip_id}/render", response_model=ClipOut, status_code=202)
def request_render(
    clip_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ClipOut:
    clip, principal = _clip_scope(db, user, clip_id, "editor")
    clip = clip_service.request_new_version(db, clip, principal.user, {})
    return ClipOut.model_validate(clip)


@router.get("/clips/{clip_id}/versions")
def list_versions(
    clip_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    clip, _ = _clip_scope(db, user, clip_id, "viewer")
    return [version_summary(version) for version in clip_service.list_versions(db, clip.id)]


@router.post("/clips/{clip_id}/versions", response_model=ClipOut, status_code=202)
def create_version(
    clip_id: str,
    payload: ClipPatchIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ClipOut:
    clip, principal = _clip_scope(db, user, clip_id, "editor")
    changes = payload.model_dump(exclude_none=True)
    if changes:
        clip = clip_service.update_clip(db, clip, principal.user, changes)
    else:
        clip = clip_service.request_new_version(db, clip, principal.user, {})
    return ClipOut.model_validate(clip)


@router.post("/clips/bulk-approve", response_model=list[ClipOut])
def bulk_approve(
    payload: BulkClipActionIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[ClipOut]:
    clips = []
    for clip_id in payload.clip_ids:
        clip, principal = _clip_scope(db, user, clip_id, "reviewer")
        clips.append(clip)
    approved = clip_service.approve_many(db, clips, user)
    return [ClipOut.model_validate(clip) for clip in approved]


@router.post("/clips/bulk-reject", response_model=list[ClipOut])
def bulk_reject(
    payload: BulkClipActionIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[ClipOut]:
    clips = []
    workspace_ids = set()
    for clip_id in payload.clip_ids:
        clip, principal = _clip_scope(db, user, clip_id, "reviewer")
        workspace_ids.add(clip.workspace_id)
        clips.append(clip)
    if len(workspace_ids) > 1:
        raise unprocessable("mixed_workspaces", "Select clips from one workspace at a time.")
    rejected = clip_service.reject_many(db, clips, user)
    return [ClipOut.model_validate(clip) for clip in rejected]


@router.post("/clips/{clip_id}/publish-previews", response_model=PublishPreviewOut)
def publish_preview(
    clip_id: str,
    payload: PublishPreviewIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PublishPreviewOut:
    clip, principal = _clip_scope(db, user, clip_id, "editor")
    connection = social.get_connection(db, clip.workspace_id, payload.connection_id)
    return publishing.preview(
        db,
        clip=clip,
        connection=connection,
        post_text=payload.post_text,
        hashtags=payload.hashtags,
        publish_mode=payload.publish_mode,
    )


@router.post("/clips/{clip_id}/publish-confirmations", response_model=SocialPostOut, status_code=201)
def confirm_publish(
    clip_id: str,
    payload: PublishConfirmIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SocialPostOut:
    clip, principal = _clip_scope(db, user, clip_id, "editor")
    connection = social.get_connection(db, clip.workspace_id, payload.connection_id)
    post = publishing.confirm(
        db,
        clip=clip,
        connection=connection,
        actor=principal.user,
        post_text=payload.post_text,
        hashtags=payload.hashtags,
        scheduled_at=payload.scheduled_at,
        publish_mode=payload.publish_mode,
        post_options=payload.post_options,
    )
    return SocialPostOut.from_row(post)


_ = SocialConnection

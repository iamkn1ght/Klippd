"""Clip review, edit and approval rules.

Approval is bound to a content version. Any edit that changes the published
video invalidates approval and returns the clip to review.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..constants import (
    APPROVAL_APPROVED,
    APPROVAL_REJECTED,
    APPROVAL_REVOKED,
    CLIP_APPROVED,
    CLIP_CANDIDATE,
    CLIP_EDITING,
    CLIP_READY_FOR_REVIEW,
    CLIP_REJECTED,
    CLIP_RENDERING,
)
from ..db import utcnow
from ..errors import conflict, not_found, unprocessable
from ..models import ApprovalRecord, Clip, ClipCandidate, EditVersion, Project, User
from .assets import validate_target_duration
from .projects import get_project, recompute_project_status

MATERIAL_FIELDS = {"start_ms", "end_ms", "aspect_ratio", "caption_style", "crop_x"}


def get_clip(db: Session, workspace_id: str, clip_id: str) -> Clip:
    clip = db.get(Clip, clip_id)
    if clip is None or clip.workspace_id != workspace_id:
        raise not_found("Clip")
    return clip


def list_clips(
    db: Session,
    project_id: str,
    *,
    status: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[Clip]:
    statement = select(Clip).where(Clip.project_id == project_id)
    if status:
        statement = statement.where(Clip.status == status)
    return list(
        db.scalars(statement.order_by(Clip.created_at).limit(min(limit, 200)).offset(max(0, offset)))
    )


def clip_counts(db: Session, project_id: str) -> dict[str, int]:
    clips = list(db.scalars(select(Clip).where(Clip.project_id == project_id)))
    return {
        "total": len(clips),
        "awaiting_review": sum(1 for clip in clips if clip.status in {CLIP_READY_FOR_REVIEW, CLIP_EDITING}),
        "approved": sum(1 for clip in clips if clip.status == CLIP_APPROVED),
        "rejected": sum(1 for clip in clips if clip.status == CLIP_REJECTED),
        "rendering": sum(1 for clip in clips if clip.status == CLIP_RENDERING),
    }


def _record_approval(db: Session, clip: Clip, action: str, actor_id: str, reason: str | None, version_id: str | None) -> None:
    db.add(
        ApprovalRecord(
            clip_id=clip.id,
            content_version_id=version_id,
            action=action,
            actor_user_id=actor_id,
            reason=reason,
        )
    )


def approve_clip(db: Session, clip: Clip, actor: User, note: str | None = None) -> Clip:
    if clip.rendered_asset_id is None or clip.current_version_id is None:
        raise conflict(
            "clip_not_rendered",
            "This clip is not rendered yet. Wait for rendering to finish.",
        )
    if clip.status not in {CLIP_READY_FOR_REVIEW, CLIP_EDITING, CLIP_CANDIDATE, CLIP_REJECTED}:
        raise conflict("clip_not_reviewable", f"A clip with status '{clip.status}' cannot be approved.")
    if clip.status == CLIP_APPROVED and clip.approved_version_id == clip.current_version_id:
        return clip

    clip.status = CLIP_APPROVED
    clip.approved_by = actor.id
    clip.approved_at = utcnow()
    clip.approved_version_id = clip.current_version_id
    clip.rejection_reason = None
    _record_approval(db, clip, APPROVAL_APPROVED, actor.id, note, clip.current_version_id)
    db.commit()
    _refresh_project(db, clip.project_id)
    return clip


def reject_clip(db: Session, clip: Clip, actor: User, reason: str | None = None) -> Clip:
    if clip.status not in {CLIP_READY_FOR_REVIEW, CLIP_EDITING, CLIP_CANDIDATE, CLIP_APPROVED}:
        raise conflict("clip_not_reviewable", f"A clip with status '{clip.status}' cannot be rejected.")
    had_approval = clip.approved_at is not None
    clip.status = CLIP_REJECTED
    clip.rejection_reason = reason
    if had_approval:
        _record_approval(db, clip, APPROVAL_REVOKED, actor.id, "Rejected after approval", clip.approved_version_id)
    clip.approved_by = None
    clip.approved_at = None
    clip.approved_version_id = None
    _record_approval(db, clip, APPROVAL_REJECTED, actor.id, reason, clip.current_version_id)
    db.commit()
    _refresh_project(db, clip.project_id)
    return clip


def revoke_approval(db: Session, clip: Clip, actor: User, reason: str | None = None) -> Clip:
    if clip.approved_at is None:
        raise conflict("not_approved", "This clip is not approved.")
    _invalidate_approval(db, clip, actor.id, reason or "Approval revoked by the user.")
    clip.status = CLIP_READY_FOR_REVIEW
    db.commit()
    _refresh_project(db, clip.project_id)
    return clip


def _invalidate_approval(db: Session, clip: Clip, actor_id: str, reason: str) -> None:
    version = clip.approved_version_id or clip.current_version_id
    clip.approved_by = None
    clip.approved_at = None
    clip.approved_version_id = None
    _record_approval(db, clip, APPROVAL_REVOKED, actor_id, reason, version)


def update_clip(db: Session, clip: Clip, actor: User, changes: dict[str, Any]) -> Clip:
    provided = {key: value for key, value in changes.items() if value is not None}
    if not provided:
        return clip

    start_ms = int(provided.get("start_ms", clip.start_ms))
    end_ms = int(provided.get("end_ms", clip.end_ms))
    validate_target_duration(start_ms, end_ms)

    # A change is material when it alters the rendered video.
    material = False
    for field in ("start_ms", "end_ms", "aspect_ratio"):
        if field in provided and provided[field] != getattr(clip, field):
            material = True
    if "caption_style" in provided or "crop_x" in provided:
        material = True

    if material and clip.approved_at is not None:
        _invalidate_approval(db, clip, actor.id, "The clip was edited after approval.")
        clip.status = CLIP_READY_FOR_REVIEW

    if "title" in provided:
        clip.title = str(provided["title"])
    clip.start_ms = start_ms
    clip.end_ms = end_ms
    clip.duration_ms = end_ms - start_ms
    if "aspect_ratio" in provided:
        clip.aspect_ratio = str(provided["aspect_ratio"])
    if not material and clip.status in {CLIP_REJECTED, CLIP_CANDIDATE} and clip.approved_at is None:
        clip.status = CLIP_EDITING

    if material:
        clip.status = CLIP_RENDERING
        clip.error_message = None
        db.commit()
        from ..jobs import enqueue

        enqueue(
            db,
            workspace_id=clip.workspace_id,
            project_id=clip.project_id,
            job_type="render_clip",
            payload={
                "clip_id": clip.id,
                "caption_style": provided.get("caption_style"),
                "crop_x": provided.get("crop_x"),
            },
            idempotency_key=None,
        )
    else:
        db.commit()
    _refresh_project(db, clip.project_id)
    return clip


def request_new_version(db: Session, clip: Clip, actor: User, config: dict[str, Any]) -> Clip:
    if clip.approved_at is not None:
        _invalidate_approval(db, clip, actor.id, "A new version was requested.")
    clip.status = CLIP_RENDERING
    db.commit()
    from ..jobs import enqueue

    enqueue(
        db,
        workspace_id=clip.workspace_id,
        project_id=clip.project_id,
        job_type="render_clip",
        payload={"clip_id": clip.id, "config": config},
    )
    _refresh_project(db, clip.project_id)
    return clip


def list_versions(db: Session, clip_id: str) -> list[EditVersion]:
    return list(
        db.scalars(select(EditVersion).where(EditVersion.clip_id == clip_id).order_by(EditVersion.version_number))
    )


def version_config(version: EditVersion) -> dict[str, Any]:
    try:
        return json.loads(version.edit_config_json or "{}")
    except json.JSONDecodeError:
        return {}


def candidate_for_clip(db: Session, clip: Clip) -> ClipCandidate | None:
    return db.get(ClipCandidate, clip.candidate_id) if clip.candidate_id else None


def list_candidates(db: Session, project_id: str) -> list[ClipCandidate]:
    return list(
        db.scalars(
            select(ClipCandidate).where(ClipCandidate.project_id == project_id).order_by(ClipCandidate.rank)
        )
    )


def approve_many(db: Session, clips: list[Clip], actor: User) -> list[Clip]:
    approved = []
    for clip in clips:
        try:
            approved.append(approve_clip(db, clip, actor))
        except Exception:
            db.rollback()
            raise
    return approved


def reject_many(db: Session, clips: list[Clip], actor: User, reason: str | None = None) -> list[Clip]:
    rejected = []
    for clip in clips:
        rejected.append(reject_clip(db, clip, actor, reason))
    return rejected


def _refresh_project(db: Session, project_id: str) -> None:
    project = db.get(Project, project_id)
    if project is not None:
        recompute_project_status(db, project)


def ensure_renderable(clip: Clip) -> None:
    if clip.end_ms <= clip.start_ms:
        raise unprocessable("invalid_clip_range", "The clip range is not valid.")

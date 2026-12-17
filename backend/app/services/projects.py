"""Project lifecycle and derived project status."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..constants import (
    CLIP_APPROVED,
    CLIP_PUBLISH_FAILED,
    CLIP_PUBLISHED,
    CLIP_PUBLISHING,
    CLIP_QUEUED_FOR_PUBLISH,
    CLIP_READY_FOR_REVIEW,
    CLIP_REJECTED,
    CLIP_RENDERING,
    CLIP_SCHEDULED,
    DEFAULT_ASPECT_RATIO,
    DEFAULT_CLIP_MAX_SECONDS,
    DEFAULT_CLIP_MIN_SECONDS,
    DEFAULT_TARGET_CLIPS,
    PROJECT_APPROVED,
    PROJECT_ARCHIVED,
    PROJECT_COMPLETED,
    PROJECT_DRAFT,
    PROJECT_PARTIALLY_APPROVED,
    PROJECT_PUBLISHED,
    PROJECT_PUBLISHING,
    PROJECT_READY_FOR_REVIEW,
)
from ..db import utcnow
from ..errors import not_found
from ..models import Clip, Project


def default_settings() -> dict[str, Any]:
    return {
        "target_clips": DEFAULT_TARGET_CLIPS,
        "min_clip_seconds": DEFAULT_CLIP_MIN_SECONDS,
        "max_clip_seconds": DEFAULT_CLIP_MAX_SECONDS,
        "aspect_ratio": DEFAULT_ASPECT_RATIO,
        "caption_style": "default",
        "source_start_seconds": None,
        "source_end_seconds": None,
    }


def create_project(
    db: Session,
    *,
    workspace_id: str,
    user_id: str,
    title: str,
    description: str | None = None,
    settings: dict[str, Any] | None = None,
    campaign_id: str | None = None,
) -> Project:
    merged = default_settings()
    if settings:
        merged.update(settings)
    project = Project(
        workspace_id=workspace_id,
        created_by=user_id,
        title=title,
        description=description,
        campaign_id=campaign_id,
        status=PROJECT_DRAFT,
        settings_json=json.dumps(merged, sort_keys=True),
    )
    db.add(project)
    db.commit()
    return project


def get_project(db: Session, workspace_id: str, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if project is None or project.workspace_id != workspace_id:
        raise not_found("Project")
    return project


def list_projects(
    db: Session,
    workspace_id: str,
    *,
    status: str | None = None,
    limit: int = 20,
    offset: int = 0,
    include_archived: bool = False,
) -> tuple[list[Project], int]:
    conditions = [Project.workspace_id == workspace_id]
    if status:
        conditions.append(Project.status == status)
    elif not include_archived:
        conditions.append(Project.status != PROJECT_ARCHIVED)
    total = db.scalar(select(func.count()).select_from(Project).where(*conditions)) or 0
    rows = list(
        db.scalars(
            select(Project)
            .where(*conditions)
            .order_by(Project.created_at.desc())
            .limit(min(limit, 100))
            .offset(max(0, offset))
        )
    )
    return rows, int(total)


def update_project(
    db: Session,
    project: Project,
    *,
    title: str | None = None,
    description: str | None = None,
    settings: dict[str, Any] | None = None,
    campaign_id: str | None = None,
    campaign_set: bool = False,
) -> Project:
    if title is not None:
        project.title = title
    if description is not None:
        project.description = description
    if campaign_set:
        project.campaign_id = campaign_id
    if settings is not None:
        merged = project_settings(project)
        merged.update(settings)
        project.settings_json = json.dumps(merged, sort_keys=True)
    db.commit()
    return project


def archive_project(db: Session, project: Project) -> Project:
    project.status = PROJECT_ARCHIVED
    project.archived_at = utcnow()
    db.commit()
    return project


def project_settings(project: Project) -> dict[str, Any]:
    try:
        data = json.loads(project.settings_json or "{}")
    except json.JSONDecodeError:
        data = {}
    merged = default_settings()
    merged.update(data or {})
    return merged


def derive_project_status(clips: list[Clip]) -> str | None:
    """Return the derived state for a set of clips, or None while work is running.

    States such as partially_approved, approved, publishing and published are
    read from clip states, not typed in by hand.
    """
    if not clips:
        return None
    statuses = {clip.status for clip in clips}
    if CLIP_RENDERING in statuses:
        return None
    waiting_for_review = CLIP_READY_FOR_REVIEW in statuses
    approved = sum(1 for clip in clips if clip.status == CLIP_APPROVED)
    queued = bool(statuses & {CLIP_QUEUED_FOR_PUBLISH, CLIP_SCHEDULED, CLIP_PUBLISHING})

    if CLIP_PUBLISHING in statuses:
        return PROJECT_PUBLISHING
    if CLIP_PUBLISHED in statuses and not waiting_for_review and not queued and not approved:
        return PROJECT_PUBLISHED
    if approved and waiting_for_review:
        return PROJECT_PARTIALLY_APPROVED
    if approved and not waiting_for_review:
        return PROJECT_APPROVED
    if waiting_for_review:
        return PROJECT_READY_FOR_REVIEW
    if all(clip.status in {CLIP_REJECTED, CLIP_PUBLISH_FAILED} for clip in clips):
        return PROJECT_COMPLETED
    return None


def recompute_project_status(db: Session, project: Project) -> str:
    """Derive the project status from its clips.

    A project can hold approved, rejected, scheduled and published clips at
    the same time; the aggregate state reflects the furthest stage reached.
    """
    if project.status == PROJECT_ARCHIVED:
        return project.status

    clips = list(db.scalars(select(Clip).where(Clip.project_id == project.id)))
    new_status = derive_project_status(clips)
    if new_status is not None and new_status != project.status:
        project.status = new_status
        project.updated_at = utcnow()
        db.commit()
    return project.status

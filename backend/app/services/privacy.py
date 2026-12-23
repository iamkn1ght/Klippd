"""Privacy flows: data export, project purge, account deletion and retention.

Rules:
* an export contains the workspace data and never provider tokens;
* a purge removes files and rows, not just a flag;
* an account delete is a soft delete of the user plus a full purge of the
  workspaces the user owns.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import iso, utcnow
from ..errors import conflict, forbidden, not_found
from ..models import (
    ApprovalRecord,
    Asset,
    AuditLog,
    Clip,
    ClipCandidate,
    ContactRequest,
    ContactRequestEvent,
    EditVersion,
    ProcessingJob,
    Project,
    PublishConfirmation,
    Review,
    SocialAccountSnapshot,
    SocialConnection,
    SocialPost,
    SocialPostMetric,
    SocialPublishJob,
    SocialSyncJob,
    Upload,
    User,
    Workspace,
    WorkspaceMember,
)
from ..storage import get_storage


def _asset_rows(db: Session, workspace_id: str) -> list[Asset]:
    return list(db.scalars(select(Asset).where(Asset.workspace_id == workspace_id)))


def _delete_files(keys: list[str]) -> int:
    storage = get_storage()
    removed = 0
    for key in keys:
        try:
            storage.delete(key)
            removed += 1
        except Exception:  # a missing file must not block the purge
            continue
    return removed


def workspace_export(db: Session, workspace: Workspace) -> dict[str, Any]:
    """Everything Klippd holds for one workspace, as plain JSON-able data."""
    projects = list(db.scalars(select(Project).where(Project.workspace_id == workspace.id)))
    clips = list(db.scalars(select(Clip).where(Clip.workspace_id == workspace.id)))
    posts = list(db.scalars(select(SocialPost).where(SocialPost.workspace_id == workspace.id)))
    connections = list(
        db.scalars(select(SocialConnection).where(SocialConnection.workspace_id == workspace.id))
    )
    assets = _asset_rows(db, workspace.id)
    candidates = list(db.scalars(select(ClipCandidate).where(ClipCandidate.workspace_id == workspace.id)))
    audits = list(
        db.scalars(
            select(AuditLog)
            .where(AuditLog.workspace_id == workspace.id)
            .order_by(AuditLog.created_at)
        )
    )
    jobs = list(db.scalars(select(ProcessingJob).where(ProcessingJob.workspace_id == workspace.id)))

    post_data = []
    for post in posts:
        metrics = list(
            db.scalars(
                select(SocialPostMetric)
                .where(SocialPostMetric.social_post_id == post.id)
                .order_by(SocialPostMetric.captured_at)
            )
        )
        confirmations = list(
            db.scalars(
                select(PublishConfirmation).where(
                    PublishConfirmation.social_post_id == post.id
                )
            )
        )
        post_data.append(
            {
                "id": post.id,
                "clip_id": post.clip_id,
                "platform": post.platform,
                "account": post.social_connection_id,
                "status": post.status,
                "publish_mode": post.publish_mode,
                "post_text": post.post_text,
                "platform_post_id": post.platform_post_id,
                "platform_post_url": post.platform_post_url,
                "scheduled_at": iso(post.scheduled_at),
                "published_at": iso(post.published_at),
                "confirmed_at": iso(post.confirmed_at),
                "created_at": iso(post.created_at),
                "confirmations": [
                    {
                        "confirmed_at": iso(row.confirmed_at),
                        "content_version_id": row.confirmed_content_version_id,
                        "method": row.confirmation_method,
                    }
                    for row in confirmations
                ],
                "metrics": [
                    {
                        "captured_at": iso(row.captured_at),
                        "views": row.views,
                        "reach": row.reach,
                        "impressions": row.impressions,
                        "likes": row.likes,
                        "comments": row.comments,
                        "shares": row.shares,
                        "saves": row.saves,
                        "clicks": row.clicks,
                        "average_watch_time_ms": row.average_watch_time_ms,
                        "total_watch_time_ms": row.total_watch_time_ms,
                        "completion_rate": row.completion_rate,
                        "engagement_rate": row.engagement_rate,
                    }
                    for row in metrics
                ],
            }
        )

    connection_data = [
        {
            "id": row.id,
            "platform": row.platform_key,
            "account_handle": row.account_handle,
            "account_display_name": row.account_display_name,
            "status": row.connection_status,
            "scopes": [scope for scope in (row.granted_scopes or "").split(" ") if scope],
            "connected_at": iso(row.connected_at),
            "last_successful_sync_at": iso(row.last_successful_sync_at),
            "account_snapshots": [
                {
                    "captured_at": iso(snapshot.captured_at),
                    "follower_count": snapshot.follower_count,
                    "views": snapshot.views,
                    "likes": snapshot.likes,
                    "comments": snapshot.comments,
                    "shares": snapshot.shares,
                }
                for snapshot in db.scalars(
                    select(SocialAccountSnapshot)
                    .where(SocialAccountSnapshot.social_connection_id == row.id)
                    .order_by(SocialAccountSnapshot.captured_at)
                )
            ],
        }
        for row in connections
    ]

    return {
        "export_format": "klippd-workspace-export-v1",
        "exported_at": iso(utcnow()),
        "workspace": {
            "id": workspace.id,
            "name": workspace.name,
            "created_at": iso(workspace.created_at),
        },
        "note": "Provider access secrets are never part of an export.",
        "projects": [
            {
                "id": row.id,
                "title": row.title,
                "description": row.description,
                "status": row.status,
                "settings": json.loads(row.settings_json or "{}"),
                "created_at": iso(row.created_at),
                "updated_at": iso(row.updated_at),
            }
            for row in projects
        ],
        "assets": [
            {
                "id": row.id,
                "project_id": row.project_id,
                "asset_type": row.asset_type,
                "original_filename": row.original_filename,
                "duration_ms": row.duration_ms,
                "created_at": iso(row.created_at),
            }
            for row in assets
        ],
        "clip_candidates": [
            {
                "id": row.id,
                "project_id": row.project_id,
                "title": row.title,
                "start_ms": row.start_ms,
                "end_ms": row.end_ms,
                "score": row.score,
                "status": row.status,
            }
            for row in candidates
        ],
        "clips": [
            {
                "id": row.id,
                "project_id": row.project_id,
                "title": row.title,
                "status": row.status,
                "start_ms": row.start_ms,
                "end_ms": row.end_ms,
                "aspect_ratio": row.aspect_ratio,
                "approved_at": iso(row.approved_at),
                "created_at": iso(row.created_at),
                "versions": [
                    {
                        "id": version.id,
                        "version_number": version.version_number,
                        "created_at": iso(version.created_at),
                        "edit_config": json.loads(version.edit_config_json or "{}"),
                    }
                    for version in db.scalars(
                        select(EditVersion)
                        .where(EditVersion.clip_id == row.id)
                        .order_by(EditVersion.version_number)
                    )
                ],
                "approval_records": [
                    {
                        "action": record.action,
                        "created_at": iso(record.created_at),
                        "reason": record.reason,
                    }
                    for record in db.scalars(
                        select(ApprovalRecord)
                        .where(ApprovalRecord.clip_id == row.id)
                        .order_by(ApprovalRecord.created_at)
                    )
                ],
            }
            for row in clips
        ],
        "publications": post_data,
        "connections": connection_data,
        "jobs": [
            {
                "id": row.id,
                "job_type": row.job_type,
                "status": row.status,
                "created_at": iso(row.created_at),
                "completed_at": iso(row.completed_at),
            }
            for row in jobs
        ],
        "audit_log": [
            {
                "action": row.action,
                "resource_type": row.resource_type,
                "resource_id": row.resource_id,
                "created_at": iso(row.created_at),
                "metadata": json.loads(row.metadata_json or "{}"),
            }
            for row in audits
        ],
    }


def delete_project_source(db: Session, project: Project) -> dict[str, int]:
    """Delete the source video, proxy, audio and transcript. Rendered clips stay."""
    source_types = {"source_video", "proxy_video", "audio"}
    assets = [
        row
        for row in db.scalars(select(Asset).where(Asset.project_id == project.id))
        if row.asset_type in source_types
    ]
    keys = [row.storage_key for row in assets if row.storage_key]
    files_removed = _delete_files(keys)
    clips = list(db.scalars(select(Clip).where(Clip.project_id == project.id)))
    for clip in clips:
        clip.asset_id = None
    for candidate in db.scalars(select(ClipCandidate).where(ClipCandidate.project_id == project.id)):
        candidate.asset_id = None
    for row in assets:
        db.delete(row)
    db.commit()
    return {"assets_removed": len(assets), "files_removed": files_removed, "clips_kept": len(clips)}


def purge_project(db: Session, project: Project, *, keep_audit: bool = True) -> dict[str, int]:
    """Delete a project's files and rows. This cannot be undone."""
    assets = list(db.scalars(select(Asset).where(Asset.project_id == project.id)))
    clips = list(db.scalars(select(Clip).where(Clip.project_id == project.id)))
    posts = list(db.scalars(select(SocialPost).where(SocialPost.workspace_id == project.workspace_id)))
    post_ids = {row.id for row in posts}
    uploads = list(db.scalars(select(Upload).where(Upload.project_id == project.id)))

    keys = {asset.storage_key for asset in assets}
    for clip in clips:
        for asset in assets:
            if asset.id == clip.rendered_asset_id:
                keys.add(asset.storage_key)
    files_removed = _delete_files([key for key in keys if key])

    # Child rows that must not survive the project.
    for clip in clips:
        clip_posts = [post for post in posts if post.clip_id == clip.id and post.id in post_ids]
        for post in clip_posts:
            for model in (SocialPostMetric, SocialPublishJob, SocialSyncJob):
                for row in db.scalars(select(model).where(model.social_post_id == post.id)):
                    db.delete(row)
            db.delete(post)
        for record in db.scalars(select(ApprovalRecord).where(ApprovalRecord.clip_id == clip.id)):
            db.delete(record)
        for version in db.scalars(select(EditVersion).where(EditVersion.clip_id == clip.id)):
            db.delete(version)
        db.delete(clip)
    for asset in assets:
        db.delete(asset)
    for upload in uploads:
        db.delete(upload)
    for job in db.scalars(select(ProcessingJob).where(ProcessingJob.project_id == project.id)):
        db.delete(job)
    for candidate in db.scalars(select(ClipCandidate).where(ClipCandidate.project_id == project.id)):
        db.delete(candidate)
    db.delete(project)
    db.commit()
    return {
        "files_removed": files_removed,
        "clips_removed": len(clips),
        "assets_removed": len(assets),
    }


def purge_workspace(db: Session, workspace: Workspace) -> dict[str, int]:
    total_files = 0
    projects = list(db.scalars(select(Project).where(Project.workspace_id == workspace.id)))
    for project in projects:
        result = purge_project(db, project)
        total_files += result["files_removed"]

    assets = _asset_rows(db, workspace.id)
    total_files += _delete_files([asset.storage_key for asset in assets])
    for asset in assets:
        db.delete(asset)

    for connection in db.scalars(
        select(SocialConnection).where(SocialConnection.workspace_id == workspace.id)
    ):
        for post in db.scalars(
            select(SocialPost).where(SocialPost.social_connection_id == connection.id)
        ):
            db.delete(post)
        for snapshot in db.scalars(
            select(SocialAccountSnapshot).where(
                SocialAccountSnapshot.social_connection_id == connection.id
            )
        ):
            db.delete(snapshot)
        db.delete(connection)

    for job in db.scalars(select(ProcessingJob).where(ProcessingJob.workspace_id == workspace.id)):
        db.delete(job)
    for audit in db.scalars(select(AuditLog).where(AuditLog.workspace_id == workspace.id)):
        db.delete(audit)
    for member in db.scalars(select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace.id)):
        db.delete(member)
    db.delete(workspace)
    db.commit()
    return {"files_removed": total_files, "projects_removed": len(projects)}


def delete_account(db: Session, user: User) -> dict[str, Any]:
    """Soft delete the user, then purge every workspace the user owns."""
    memberships = list(db.scalars(select(WorkspaceMember).where(WorkspaceMember.user_id == user.id)))
    owned = [
        db.get(Workspace, membership.workspace_id)
        for membership in memberships
        if membership.role == "owner"
    ]
    purged = []
    for workspace in owned:
        if workspace is None:
            continue
        other_owners = [
            membership
            for membership in db.scalars(
                select(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == workspace.id,
                    WorkspaceMember.user_id != user.id,
                    WorkspaceMember.role == "owner",
                )
            )
        ]
        if other_owners:
            continue
        purged.append(workspace.id)
        purge_workspace(db, workspace)

    for membership in db.scalars(select(WorkspaceMember).where(WorkspaceMember.user_id == user.id)):
        db.delete(membership)

    # Reviews belong to the person, so the account delete removes them too.
    for review in list(db.scalars(select(Review).where(Review.user_id == user.id))):
        db.delete(review)

    user.deleted_at = utcnow()
    user.email = f"deleted+{user.id}@klippd.invalid"
    user.display_name = "Deleted account"
    user.password_hash = "!deleted"
    db.commit()
    from .reviews import clear_public_cache

    clear_public_cache()
    return {"deleted": True, "purged_workspaces": purged}


def apply_retention(db: Session, *, dry_run: bool = True) -> dict[str, Any]:
    """Remove old uploads, jobs and audit rows.

    ``KLIPPD_RETENTION_DAYS`` removes source video and rendered clips for
    projects that have not changed in that period. Zero keeps everything.
    """
    settings = get_settings()
    now = utcnow()
    result: dict[str, Any] = {"dry_run": dry_run, "deleted": {}}

    if settings.retention_job_days > 0:
        cutoff = now - timedelta(days=settings.retention_job_days)
        stale_jobs = list(
            db.scalars(
                select(ProcessingJob).where(
                    ProcessingJob.status.in_(["succeeded", "failed", "cancelled"]),
                    ProcessingJob.created_at < cutoff,
                )
            )
        )
        result["deleted"]["processing_jobs"] = len(stale_jobs)
        if not dry_run:
            for job in stale_jobs:
                db.delete(job)
            db.commit()

    if settings.retention_audit_log_days > 0:
        cutoff = now - timedelta(days=settings.retention_audit_log_days)
        stale_logs = list(db.scalars(select(AuditLog).where(AuditLog.created_at < cutoff)))
        result["deleted"]["audit_logs"] = len(stale_logs)
        if not dry_run:
            for row in stale_logs:
                db.delete(row)
            db.commit()

    if settings.contact_retention_days > 0:
        cutoff = now - timedelta(days=settings.contact_retention_days)
        stale_requests = list(
            db.scalars(select(ContactRequest).where(ContactRequest.created_at < cutoff))
        )
        result["deleted"]["contact_requests"] = len(stale_requests)
        if not dry_run:
            for row in stale_requests:
                db.delete(row)
            db.commit()

    expired_uploads = list(
        db.scalars(
            select(Upload).where(
                Upload.status.in_(["pending", "uploaded"]),
                Upload.expires_at < now,
            )
        )
    )
    result["deleted"]["expired_uploads"] = len(expired_uploads)
    if not dry_run:
        for upload in expired_uploads:
            db.delete(upload)
        db.commit()

    if settings.retention_days > 0:
        cutoff = now - timedelta(days=settings.retention_days)
        old_assets = [
            asset
            for asset in db.scalars(select(Asset).where(Asset.created_at < cutoff))
            if asset.asset_type in {"source_video", "audio"}
        ]
        result["deleted"]["old_media_files"] = len(old_assets)
        if not dry_run:
            _delete_files([asset.storage_key for asset in old_assets])
            for asset in old_assets:
                asset.deleted_at = utcnow()
                asset.processing_status = "deleted"
            db.commit()

    result["retention_days"] = settings.retention_days
    result["retention_job_days"] = settings.retention_job_days
    result["retention_audit_log_days"] = settings.retention_audit_log_days
    result["contact_retention_days"] = settings.contact_retention_days
    return result


def require_owner(user: User, workspace: Workspace) -> None:
    if workspace.owner_user_id != user.id:
        raise forbidden("Only the workspace owner can do this.")


def get_owned_workspace(db: Session, user: User, workspace_id: str) -> Workspace:
    workspace = db.get(Workspace, workspace_id)
    if workspace is None:
        raise not_found("Workspace")
    membership = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user.id,
        )
    )
    if membership is None:
        raise not_found("Workspace")
    if membership.role != "owner":
        raise conflict("owner_required", "Only a workspace owner can do this.")
    return workspace

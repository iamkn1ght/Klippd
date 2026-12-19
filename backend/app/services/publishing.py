"""Publishing: preview, explicit confirmation, submit, reconcile, retry."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..constants import (
    CLIP_APPROVED,
    CLIP_PUBLISH_FAILED,
    CLIP_PUBLISHED,
    CLIP_PUBLISHING,
    CLIP_QUEUED_FOR_PUBLISH,
    CLIP_SCHEDULED,
    CONN_CONNECTED,
    POST_AWAITING_USER,
    POST_CANCELLED,
    POST_FAILED,
    POST_OUTCOME_UNKNOWN,
    POST_PROCESSING,
    POST_PUBLISHED,
    POST_QUEUED,
    POST_SCHEDULED,
    POST_SUBMITTING,
)
from ..db import utcnow
from ..errors import JobFailure, conflict, not_found, unprocessable
from ..jobs import enqueue, job_payload
from ..models import (
    Asset,
    Clip,
    Project,
    PublishConfirmation,
    SocialConnection,
    SocialPost,
    SocialPublishJob,
    User,
)
from ..providers.social import ProviderError, get_provider
from ..schemas import PublishPreviewOut
from ..storage import get_storage
from .social import access_token_for, get_connection, mark_needs_reauth
from .projects import recompute_project_status
from . import contact as contact_service


def _normalize_hashtags(hashtags: list[str]) -> list[str]:
    cleaned: list[str] = []
    for tag in hashtags:
        value = tag.strip().lstrip("#")
        if not value:
            continue
        cleaned.append(value[:80])
    # Preserve order, drop duplicates (case-insensitive).
    seen: set[str] = set()
    result: list[str] = []
    for tag in cleaned:
        if tag.lower() in seen:
            continue
        seen.add(tag.lower())
        result.append(tag)
    return result[:30]


def compose_text(post_text: str, hashtags: list[str]) -> str:
    tags = _normalize_hashtags(hashtags)
    suffix = " ".join(f"#{tag}" for tag in tags)
    text = post_text.strip()
    return (text + ("\n\n" + suffix if suffix else "")).strip()


def _require_approved(clip: Clip) -> None:
    if clip.approved_at is None or clip.approved_by is None:
        raise conflict("clip_not_approved", "Only an approved clip can be published.")
    if clip.approved_version_id is None or clip.approved_version_id != clip.current_version_id:
        raise conflict(
            "approval_outdated",
            "The clip changed after approval. Approve the current version again.",
        )
    if clip.rendered_asset_id is None:
        raise conflict("clip_not_rendered", "The approved clip has no rendered file.")


def _resolve_mode(capabilities, requested: str | None) -> str:
    modes = capabilities.allowed_modes()
    if not modes:
        return capabilities.publish_mode
    if requested is None:
        return modes[0]
    if requested not in modes:
        raise unprocessable(
            "publish_mode_unsupported",
            f"This platform does not support the publish mode '{requested}'.",
            {"supported": modes},
        )
    return requested


def preview(
    db: Session,
    *,
    clip: Clip,
    connection: SocialConnection,
    post_text: str,
    hashtags: list[str],
    publish_mode: str | None = None,
) -> PublishPreviewOut:
    _require_approved(clip)
    suspended = contact_service.clip_suspension_reason(db, clip)
    if suspended:
        raise contact_service.suspension_error(suspended)
    if connection.workspace_id != clip.workspace_id:
        raise not_found("Connection")
    provider = get_provider(connection.platform_key)
    capabilities = provider.capabilities()
    mode = _resolve_mode(capabilities, publish_mode)
    text = compose_text(post_text, hashtags)
    warnings: list[str] = []
    if connection.connection_status != CONN_CONNECTED:
        warnings.append("This account is not connected. Reconnect it before publishing.")
    if mode == "upload_draft":
        warnings.append(
            "Draft mode uploads the video as private. It is not public until you finish "
            "the post in the platform's own app."
        )
    if capabilities.publish_mode == "upload_draft":
        warnings.append(
            "This platform requires a final step in its own app. Klippd uploads the video, "
            "but it will not be public until you finish the post there."
        )
    if capabilities.publish_mode == "none":
        warnings.append(
            "Publishing is not available for this platform on this server. "
            "Add the developer app credentials to enable it."
        )
    if capabilities.character_limit and len(text) > capabilities.character_limit:
        warnings.append(
            f"The text is longer than the platform limit of {capabilities.character_limit} characters."
        )
    if not capabilities.supports_post_metrics:
        warnings.append("Post metrics are not available for this platform.")
    warnings.append("Scheduling runs in Klippd time (UTC stored, shown in your timezone).")

    version = db.get(Asset, clip.rendered_asset_id)
    return PublishPreviewOut(
        clip_id=clip.id,
        connection_id=connection.id,
        platform=connection.platform_key,
        composer_fields=_composer_fields(connection.platform_key),
        content_version_id=clip.current_version_id,
        clip_title=clip.title,
        duration_ms=version.duration_ms if version and version.duration_ms else clip.duration_ms,
        post_text=text,
        hashtags=_normalize_hashtags(hashtags),
        publish_mode=mode,
        publish_modes=capabilities.allowed_modes(),
        supports_scheduling=True,
        warnings=warnings,
        character_limit=capabilities.character_limit,
        characters_used=len(text),
    )


def _composer_fields(platform: str) -> dict[str, Any] | None:
    """Internal TikTok composer fields. No live TikTok request is made."""
    if platform != "tiktok" or not get_settings().feature_tiktok_composer:
        return None
    return {
        "privacy_level_options": ["PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "SELF_ONLY"],
        "allow_comments": True,
        "allow_duet": True,
        "allow_stitch": True,
        "disclosure_default": False,
        "music_consent_required": True,
        "note": "Internal fields behind a feature flag. No live TikTok request is made.",
    }


def confirm(
    db: Session,
    *,
    clip: Clip,
    connection: SocialConnection,
    actor: User,
    post_text: str,
    hashtags: list[str],
    scheduled_at=None,
    publish_mode: str | None = None,
    post_options: dict[str, Any] | None = None,
) -> SocialPost:
    _require_approved(clip)
    suspended = contact_service.clip_suspension_reason(db, clip)
    if suspended:
        raise contact_service.suspension_error(suspended)
    if connection.workspace_id != clip.workspace_id:
        raise not_found("Connection")
    if connection.connection_status != CONN_CONNECTED:
        raise conflict("connection_not_ready", "This account is not connected. Reconnect it first.")

    provider = get_provider(connection.platform_key)
    capabilities = provider.capabilities()
    mode = _resolve_mode(capabilities, publish_mode)
    if not capabilities.can_publish:
        raise conflict(
            "publishing_not_available",
            capabilities.notes[0]
            if capabilities.notes
            else f"Publishing to {connection.platform_key} is not configured on this server.",
            {"setup": getattr(provider, "setup_message", None)},
        )

    final_text = compose_text(post_text, hashtags)
    if capabilities.character_limit and len(final_text) > capabilities.character_limit:
        raise unprocessable(
            "caption_too_long",
            f"The caption is longer than the {capabilities.character_limit} character limit.",
            {"characters": len(final_text)},
        )
    if not final_text:
        raise unprocessable("caption_required", "Write the post text before publishing.")

    existing = db.scalar(
        select(SocialPost).where(
            SocialPost.clip_id == clip.id,
            SocialPost.social_connection_id == connection.id,
            SocialPost.content_version_id == clip.current_version_id,
            SocialPost.status != POST_CANCELLED,
        )
    )
    if existing is not None:
        raise conflict(
            "already_scheduled",
            "This clip is already prepared for this account.",
            {"social_post_id": existing.id, "status": existing.status},
        )

    scheduled = scheduled_at
    if scheduled is not None and scheduled.tzinfo is None:
        scheduled = scheduled.replace(tzinfo=utcnow().tzinfo)

    status = POST_QUEUED
    if scheduled is not None and scheduled > utcnow():
        status = POST_SCHEDULED

    post = SocialPost(
        workspace_id=clip.workspace_id,
        clip_id=clip.id,
        social_connection_id=connection.id,
        platform=connection.platform_key,
        post_text=final_text,
        hashtags_json=json.dumps(_normalize_hashtags(hashtags)),
        post_options_json=(
            json.dumps(post_options)
            if connection.platform_key == "tiktok"
            and get_settings().feature_tiktok_composer
            and post_options
            else "{}"
        ),
        media_asset_id=clip.rendered_asset_id,
        content_version_id=clip.current_version_id,
        publish_mode=mode,
        scheduled_at=scheduled,
        confirmed_by_user_id=actor.id,
        confirmed_at=utcnow(),
        status=status,
        idempotency_key=uuid.uuid4().hex,
    )
    db.add(post)
    db.flush()

    db.add(
        PublishConfirmation(
            social_post_id=post.id,
            actor_user_id=actor.id,
            confirmed_content_version_id=clip.current_version_id,
            confirmed_post_text=final_text,
            confirmed_destination_account_id=connection.id,
            confirmed_at=utcnow(),
            confirmation_method="explicit",
        )
    )

    clip.status = CLIP_SCHEDULED if status == POST_SCHEDULED else CLIP_QUEUED_FOR_PUBLISH
    audit.record(
        db,
        workspace_id=clip.workspace_id,
        actor_user_id=actor.id,
        action="publish.confirmed",
        resource_type="social_post",
        resource_id=post.id,
        metadata={
            "clip_id": clip.id,
            "connection_id": connection.id,
            "platform": connection.platform_key,
            "scheduled_at": scheduled.isoformat() if scheduled else None,
            "content_version_id": clip.current_version_id,
        },
    )
    db.commit()

    if status == POST_QUEUED:
        _enqueue_publish(db, post)
    project = db.get(Project, clip.project_id)
    if project is not None:
        recompute_project_status(db, project)
    return post


def _enqueue_publish(db: Session, post: SocialPost) -> None:
    # One key per attempt: the post record itself prevents duplicate publications.
    enqueue(
        db,
        workspace_id=post.workspace_id,
        job_type="publish_post",
        payload={"social_post_id": post.id},
        idempotency_key=f"publish_post:{post.id}:{uuid.uuid4().hex[:10]}",
    )


def handle_publish_post(db: Session, job) -> dict:
    """Worker entry point. It never resubmits a post automatically."""
    payload = job_payload(job)
    post = db.get(SocialPost, payload.get("social_post_id"))
    if post is None:
        raise JobFailure("post_missing", "The publication record no longer exists.")
    if post.status not in {POST_QUEUED, POST_SCHEDULED}:
        return {"skipped": True, "status": post.status}

    clip = db.get(Clip, post.clip_id)
    connection = db.get(SocialConnection, post.social_connection_id)
    if clip is None or connection is None:
        raise JobFailure("post_broken", "The clip or connection for this post is missing.")

    publish_job = SocialPublishJob(
        social_post_id=post.id,
        status="running",
        attempt_count=1,
        idempotency_key=f"{post.idempotency_key}:1",
        started_at=utcnow(),
    )
    db.add(publish_job)
    db.commit()

    try:
        suspended = contact_service.clip_suspension_reason(db, clip)
        if suspended:
            raise JobFailure("content_suspended", "The clip or its project is suspended during a review.")
        if clip.approved_at is None or clip.approved_version_id != post.content_version_id:
            raise JobFailure("approval_missing", "The clip is no longer approved for this version.")
        token = access_token_for(db, connection)
        media_asset = db.get(Asset, post.media_asset_id) if post.media_asset_id else None
        if media_asset is None:
            raise JobFailure("media_missing", "The rendered clip file is missing.")
        provider = get_provider(connection.platform_key)
        media_path = get_storage().local_path(media_asset.storage_key)

        post.status = POST_SUBMITTING
        post.submitted_at = utcnow()
        db.commit()

        result = provider.publish_video(
            access_token=token,
            media_path=media_path,
            title=post.post_text,
            options={"privacy_level": "SELF_ONLY", "publish_mode": post.publish_mode},
        )
    except ProviderError as exc:
        # A network failure may happen after the platform accepted the video.
        # In that case the true state is unknown, and a retry could duplicate it.
        unknown = exc.retryable or exc.code in {
            "network_error",
            "timeout",
            "connection_error",
            "unknown_outcome",
        }
        publish_job.status = "failed"
        publish_job.last_error_code = exc.code
        publish_job.last_error_message = exc.message
        publish_job.completed_at = utcnow()
        post.status = POST_OUTCOME_UNKNOWN if unknown else POST_FAILED
        post.last_error_code = exc.code
        post.last_error_message = (
            "The platform did not confirm the result. Check the account before you retry."
            if unknown
            else exc.message
        )
        post.last_status_checked_at = utcnow()
        if exc.code in {"authorization_expired", "invalid_token"}:
            mark_needs_reauth(connection, exc.code, exc.message)
        if clip is not None:
            clip.status = CLIP_PUBLISHING if unknown else CLIP_PUBLISH_FAILED
        db.commit()
        raise JobFailure(exc.code, exc.message, retryable=False) from exc
    except JobFailure as exc:
        publish_job.status = "failed"
        publish_job.last_error_code = exc.code
        publish_job.last_error_message = exc.message
        publish_job.completed_at = utcnow()
        post.status = POST_FAILED
        post.last_error_code = exc.code
        post.last_error_message = exc.message
        db.commit()
        raise
    except Exception as exc:  # unexpected: keep the record honest
        publish_job.status = "failed"
        publish_job.last_error_code = "unexpected_error"
        publish_job.last_error_message = str(exc)[:500]
        publish_job.completed_at = utcnow()
        post.status = POST_OUTCOME_UNKNOWN
        post.last_error_code = "unexpected_error"
        post.last_error_message = "The publisher stopped before it read the result. Check the account."
        db.commit()
        raise JobFailure("unexpected_error", "The publisher stopped with an unexpected error.") from exc

    publish_job.provider_request_id = result.request_id or result.platform_post_id
    publish_job.completed_at = utcnow()
    post.platform_post_id = result.platform_post_id
    post.platform_post_url = result.post_url
    post.last_status_checked_at = utcnow()
    post.last_error_code = None
    post.last_error_message = None
    post.provider_response_metadata_json = json.dumps(result.raw or {}, default=str)[:4000]

    if result.status == "published":
        post.status = POST_PUBLISHED
        post.published_at = utcnow()
        publish_job.status = "succeeded"
        clip.status = CLIP_PUBLISHED
    elif result.status == "awaiting_user":
        post.status = POST_AWAITING_USER
        publish_job.status = "succeeded"
        clip.status = CLIP_PUBLISHING
    elif result.status == "failed":
        post.status = POST_FAILED
        post.last_error_code = "platform_rejected"
        post.last_error_message = result.detail or "The platform rejected the post."
        publish_job.status = "failed"
        clip.status = CLIP_PUBLISH_FAILED
    else:
        post.status = POST_PROCESSING
        publish_job.status = "succeeded"
        clip.status = CLIP_PUBLISHING

    db.commit()
    project = db.get(Project, clip.project_id)
    if project is not None:
        recompute_project_status(db, project)
    return {"status": post.status, "platform_post_id": post.platform_post_id}


def reconcile(db: Session, post: SocialPost, actor: User | None = None) -> SocialPost:
    if post.status in {POST_CANCELLED, POST_QUEUED, POST_SCHEDULED}:
        raise conflict("not_submitted", "This post has not been sent to the platform yet.")
    connection = db.get(SocialConnection, post.social_connection_id)
    if connection is None:
        raise conflict("connection_missing", "The connection for this post no longer exists.")
    if not post.platform_post_id:
        raise conflict(
            "no_platform_id",
            "The platform never returned an identifier. Cancel this post and publish again.",
        )
    provider = get_provider(connection.platform_key)
    token = access_token_for(db, connection)
    try:
        status = provider.fetch_post_status(access_token=token, platform_post_id=post.platform_post_id)
    except ProviderError as exc:
        if exc.code in {"authorization_expired", "invalid_token"}:
            mark_needs_reauth(connection, exc.code, exc.message)
            db.commit()
        raise conflict(exc.code, exc.message) from exc

    post.last_status_checked_at = utcnow()
    clip = db.get(Clip, post.clip_id)
    if status.state == "published":
        post.status = POST_PUBLISHED
        post.published_at = post.published_at or utcnow()
        if status.platform_post_id:
            post.platform_post_id = status.platform_post_id
        post.platform_post_url = status.post_url or post.platform_post_url
        post.last_error_code = None
        post.last_error_message = None
        if clip is not None:
            clip.status = CLIP_PUBLISHED
    elif status.state == "failed":
        post.status = POST_FAILED
        post.last_error_code = status.error_code or "platform_publish_failed"
        post.last_error_message = status.error_message or "The platform reported a failure."
        if clip is not None:
            clip.status = CLIP_PUBLISH_FAILED
    else:
        post.status = POST_PROCESSING
        post.last_error_code = None
        post.last_error_message = status.detail
        if clip is not None and clip.status != CLIP_PUBLISHED:
            clip.status = CLIP_PUBLISHING
    db.commit()
    if clip is not None:
        project = db.get(Project, clip.project_id)
        if project is not None:
            recompute_project_status(db, project)

    if actor is not None:
        audit.record(
            db,
            workspace_id=post.workspace_id,
            actor_user_id=actor.id,
            action="publish.reconciled",
            resource_type="social_post",
            resource_id=post.id,
            metadata={"status": post.status},
        )
        db.commit()
    return post


def was_submitted(post: SocialPost) -> bool:
    try:
        metadata = json.loads(post.provider_response_metadata_json or "{}")
    except json.JSONDecodeError:
        metadata = {}
    return bool(post.platform_post_id) or post.submitted_at is not None or metadata.get("submitted") is True


def retry(db: Session, post: SocialPost, actor: User) -> SocialPost:
    if post.status == POST_OUTCOME_UNKNOWN:
        raise conflict(
            "outcome_unknown",
            "The platform may hold this post. Open the account, then resolve the outcome.",
        )
    if post.status != POST_FAILED:
        raise conflict("not_failed", "Only a failed post can be retried.")
    # A retry is only safe when the platform definitely did not accept the post.
    safe_when_rejected = (
        post.last_error_code in {"platform_rejected", "resolved_not_published"}
        and not post.platform_post_id
    )
    if post.platform_post_id or (post.submitted_at is not None and not safe_when_rejected):
        raise conflict(
            "reconcile_required",
            "This post may already exist on the platform. Reconcile the status first to avoid a duplicate.",
            {"platform_post_id": post.platform_post_id},
        )
    post.status = POST_QUEUED
    post.last_error_code = None
    post.last_error_message = None
    db.commit()
    _enqueue_publish(db, post)
    audit.record(
        db,
        workspace_id=post.workspace_id,
        actor_user_id=actor.id,
        action="publish.retried",
        resource_type="social_post",
        resource_id=post.id,
    )
    db.commit()
    return post


def resolve_unknown(
    db: Session,
    post: SocialPost,
    actor: User,
    *,
    published: bool,
    platform_post_id: str | None = None,
    post_url: str | None = None,
) -> SocialPost:
    """A person checked the platform and states the true outcome."""
    if post.status != POST_OUTCOME_UNKNOWN:
        raise conflict("not_unknown", "This post does not have an unknown outcome.")
    clip = db.get(Clip, post.clip_id)
    if published:
        post.status = POST_PUBLISHED
        post.published_at = post.published_at or utcnow()
        post.platform_post_id = platform_post_id or post.platform_post_id
        post.platform_post_url = post_url or post.platform_post_url
        post.last_error_code = None
        post.last_error_message = None
        if clip is not None:
            clip.status = CLIP_PUBLISHED
    else:
        post.status = POST_FAILED
        post.last_error_code = "resolved_not_published"
        post.last_error_message = "A person checked the platform: the post is not there."
        if clip is not None and clip.status == CLIP_PUBLISHING:
            clip.status = CLIP_APPROVED
    db.commit()
    if clip is not None:
        project = db.get(Project, clip.project_id)
        if project is not None:
            recompute_project_status(db, project)
    audit.record(
        db,
        workspace_id=post.workspace_id,
        actor_user_id=actor.id,
        action="publish.outcome_resolved",
        resource_type="social_post",
        resource_id=post.id,
        metadata={"published": published, "platform_post_id": post.platform_post_id},
    )
    db.commit()
    return post


def cancel(db: Session, post: SocialPost, actor: User) -> SocialPost:
    if post.status not in {POST_QUEUED, POST_SCHEDULED}:
        raise conflict(
            "cannot_cancel",
            "Only a queued or scheduled post can be cancelled. "
            "After the platform accepts a post, remove it on the platform itself.",
        )
    post.status = POST_CANCELLED
    db.commit()
    clip = db.get(Clip, post.clip_id)
    if clip is not None and clip.status in {CLIP_QUEUED_FOR_PUBLISH, CLIP_SCHEDULED}:
        clip.status = CLIP_APPROVED
        db.commit()
        project = db.get(Project, clip.project_id)
        if project is not None:
            recompute_project_status(db, project)
    audit.record(
        db,
        workspace_id=post.workspace_id,
        actor_user_id=actor.id,
        action="publish.cancelled",
        resource_type="social_post",
        resource_id=post.id,
    )
    db.commit()
    return post


def list_posts(
    db: Session,
    workspace_id: str,
    *,
    status: str | None = None,
    clip_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[SocialPost]:
    statement = select(SocialPost).where(SocialPost.workspace_id == workspace_id)
    if status:
        statement = statement.where(SocialPost.status == status)
    if clip_id:
        statement = statement.where(SocialPost.clip_id == clip_id)
    return list(
        db.scalars(statement.order_by(SocialPost.created_at.desc()).limit(min(limit, 200)).offset(max(0, offset)))
    )


def get_post(db: Session, workspace_id: str, post_id: str) -> SocialPost:
    post = db.get(SocialPost, post_id)
    if post is None or post.workspace_id != workspace_id:
        raise not_found("Publication")
    return post


def release_due_scheduled(db: Session) -> int:
    """Move due scheduled posts to the queue. Called by the worker loop."""
    now = utcnow()
    due = list(
        db.scalars(
            select(SocialPost).where(
                SocialPost.status == POST_SCHEDULED,
                SocialPost.scheduled_at.is_not(None),
                SocialPost.scheduled_at <= now,
            )
        )
    )
    for post in due:
        post.status = POST_QUEUED
        db.commit()
        _enqueue_publish(db, post)
    return len(due)


_ = (POST_AWAITING_USER, POST_PROCESSING, timedelta)

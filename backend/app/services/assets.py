"""Upload sessions, asset records and signed media access."""

from __future__ import annotations

import mimetypes
from datetime import timedelta
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..constants import ASSET_PENDING, ASSET_READY, PROJECT_IMPORTING
from ..db import utcnow
from ..errors import ApiError, bad_request, not_found, unprocessable
from ..models import Asset, Project, Upload, User
from ..security import create_token
from ..storage import StorageError, get_storage
from .projects import project_settings

ALLOWED_MIME = {
    "video/mp4",
    "video/quicktime",
    "video/webm",
    "video/x-matroska",
    "video/x-msvideo",
    "video/mpeg",
}
DEFAULT_EXTENSIONS = {
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/webm": ".webm",
    "video/x-matroska": ".mkv",
    "video/x-msvideo": ".avi",
    "video/mpeg": ".mpeg",
}
UPLOAD_TTL = timedelta(hours=2)


def storage_status(db: Session) -> dict:
    """Used asset storage against the configured free-tier allowance."""
    settings = get_settings()
    used = int(
        db.scalar(
            select(func.coalesce(func.sum(Asset.file_size), 0)).where(Asset.deleted_at.is_(None))
        )
        or 0
    )
    limit_mb = max(0, int(settings.storage_quota_mb))
    limit_bytes = limit_mb * 1024 * 1024 if limit_mb else 0
    percent = round((used / limit_bytes) * 100, 1) if limit_bytes else None
    warning = None
    if limit_bytes:
        if used >= limit_bytes:
            warning = "full"
        elif used >= int(limit_bytes * 0.8):
            warning = "near_limit"
    return {
        "used_bytes": used,
        "limit_bytes": limit_bytes,
        "limit_mb": limit_mb,
        "percent": percent,
        "warning": warning,
    }


def _safe_suffix(filename: str, mime_type: str) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix and len(suffix) <= 6 and suffix.replace(".", "").isalnum():
        return suffix
    return DEFAULT_EXTENSIONS.get(mime_type) or mimetypes.guess_extension(mime_type) or ".mp4"


def init_upload(
    db: Session,
    *,
    project: Project,
    user: User,
    filename: str,
    mime_type: str,
    size: int,
    rights_confirmed: bool,
) -> tuple[Upload, str]:
    settings = get_settings()
    normalized_mime = mime_type.lower().split(";")[0].strip()
    if not rights_confirmed:
        raise bad_request(
            "rights_not_confirmed",
            "You must confirm that you own this video or have permission to use it.",
        )
    if normalized_mime not in ALLOWED_MIME:
        raise bad_request(
            "unsupported_media_type",
            "Upload an MP4, MOV, WebM, MKV, AVI or MPEG video.",
            {"mime_type": normalized_mime},
        )
    max_bytes = settings.max_upload_mb * 1024 * 1024
    if size > max_bytes:
        raise bad_request(
            "file_too_large",
            f"The file is larger than the {settings.max_upload_mb} MB limit.",
            {"max_bytes": max_bytes},
        )
    quota = storage_status(db)
    limit_bytes = quota["limit_bytes"]
    if limit_bytes and quota["used_bytes"] + max(0, size) > limit_bytes:
        free_mb = max(0, limit_bytes - quota["used_bytes"]) // (1024 * 1024)
        raise ApiError(
            507,
            "storage_full",
            f"Storage is full. Only {free_mb} MB is free. Delete old projects or clips to free space.",
            {"used_bytes": quota["used_bytes"], "limit_bytes": limit_bytes, "free_bytes": max(0, limit_bytes - quota["used_bytes"])},
        )

    upload = Upload(
        workspace_id=project.workspace_id,
        project_id=project.id,
        created_by=user.id,
        storage_key=f"workspaces/{project.workspace_id}/projects/{project.id}/source/"
        f"{utcnow().timestamp():.0f}{_safe_suffix(filename, normalized_mime)}",
        original_filename=filename,
        mime_type=normalized_mime,
        declared_size=size,
        rights_confirmed=True,
        status="pending",
        expires_at=utcnow() + UPLOAD_TTL,
    )
    db.add(upload)
    db.flush()

    token = create_token(
        upload.id,
        settings.secret_key,
        ttl_seconds=int(UPLOAD_TTL.total_seconds()),
        purpose="upload",
    )
    project.status = PROJECT_IMPORTING
    db.commit()

    url = f"{settings.api_base_url.rstrip('/')}/api/v1/uploads/{upload.id}/content?token={token}"
    return upload, url


def find_upload_for_token(
    db: Session,
    upload_id: str,
    token: str,
    *,
    allowed_statuses: tuple[str, ...] = ("pending",),
) -> Upload:
    from ..security import decode_token

    payload = decode_token(token, get_settings().secret_key, purpose="upload")
    if payload.get("sub") != upload_id:
        raise bad_request("upload_token_mismatch", "This upload link does not match the upload.")
    upload = db.get(Upload, upload_id)
    if upload is None:
        raise not_found("Upload")
    if upload.expires_at.replace(tzinfo=None) < utcnow().replace(tzinfo=None):
        raise bad_request("upload_link_expired", "This upload link expired. Start a new upload.")
    if upload.status not in allowed_statuses:
        raise bad_request("upload_already_used", "This upload link was already used.")
    return upload


def receive_content(db: Session, upload: Upload, stream: BinaryIO) -> Upload:
    settings = get_settings()
    max_bytes = settings.max_upload_mb * 1024 * 1024
    storage = get_storage()
    try:
        written = storage.save_stream(upload.storage_key, stream, max_bytes)
    except StorageError as exc:
        raise bad_request("upload_failed", str(exc)) from exc
    upload.received_size = written
    upload.status = "uploaded"
    upload.completed_at = utcnow()
    db.commit()
    return upload


def complete_upload(db: Session, upload: Upload) -> Asset:
    if upload.status != "uploaded":
        raise bad_request("upload_incomplete", "Send the file content before completing the upload.")
    from ..storage import checksum_file

    asset = Asset(
        workspace_id=upload.workspace_id,
        project_id=upload.project_id,
        asset_type="source_video",
        storage_key=upload.storage_key,
        original_filename=upload.original_filename,
        mime_type=upload.mime_type,
        file_size=upload.received_size or upload.declared_size,
        processing_status=ASSET_PENDING,
        checksum=checksum_file(upload.storage_key),
    )
    db.add(asset)
    upload.status = "completed"
    db.commit()

    from ..jobs import enqueue

    enqueue(
        db,
        workspace_id=upload.workspace_id,
        project_id=upload.project_id,
        asset_id=asset.id,
        job_type="probe_asset",
        payload={"asset_id": asset.id},
        idempotency_key=f"probe_asset:{asset.id}",
    )
    return asset


def get_asset(db: Session, workspace_id: str, asset_id: str) -> Asset:
    asset = db.get(Asset, asset_id)
    if asset is None or asset.workspace_id != workspace_id:
        raise not_found("Asset")
    return asset


def sign_download(asset: Asset) -> tuple[str, object]:
    settings = get_settings()
    ttl = int(timedelta(minutes=30).total_seconds())
    token = create_token(asset.id, settings.secret_key, ttl_seconds=ttl, purpose="download")
    url = f"{settings.api_base_url.rstrip('/')}/api/v1/assets/{asset.id}/content?token={token}"
    return url, utcnow() + timedelta(seconds=ttl)


def mark_asset_ready(db: Session, asset: Asset) -> Asset:
    asset.processing_status = ASSET_READY
    db.commit()
    return asset


def source_asset_for_project(db: Session, project_id: str) -> Asset | None:
    return db.scalar(
        select(Asset)
        .where(Asset.project_id == project_id, Asset.asset_type == "source_video")
        .order_by(Asset.created_at.desc())
    )


def set_project_error(db: Session, project: Project, code: str, message: str) -> None:
    from ..constants import PROJECT_FAILED

    project.status = PROJECT_FAILED
    project.error_code = code
    project.error_message = message
    db.commit()


def project_targets(project: Project) -> dict:
    return project_settings(project)


def validate_target_duration(start_ms: int, end_ms: int) -> None:
    if end_ms <= start_ms:
        raise unprocessable("invalid_clip_range", "The clip end must come after the start.")
    if end_ms - start_ms < 2000:
        raise unprocessable("clip_too_short", "A clip must be at least 2 seconds long.")

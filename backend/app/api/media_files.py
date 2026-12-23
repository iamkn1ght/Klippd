"""Upload content endpoints and signed asset download."""

from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import Principal, current_user, require_role
from ..errors import bad_request, not_found, unauthorized
from ..models import Asset, User
from ..schemas import AssetOut
from ..security import decode_token
from ..services import assets as asset_service
from ..storage import get_storage

router = APIRouter()


@router.put("/uploads/{upload_id}/content")
async def upload_content(
    upload_id: str,
    token: str,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    upload = asset_service.find_upload_for_token(db, upload_id, token)
    limit = get_settings().max_upload_mb * 1024 * 1024
    spooled = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
    received = 0
    try:
        async for chunk in request.stream():
            received += len(chunk)
            if received > limit:
                raise bad_request("file_too_large", f"The file is larger than the {limit // (1024 * 1024)} MB limit.")
            spooled.write(chunk)
        if received == 0:
            raise bad_request("empty_upload", "The uploaded file is empty.")
        spooled.seek(0)
        asset_service.receive_content(db, upload, spooled)
    finally:
        spooled.close()
    return {"upload_id": upload.id, "received_size": received, "status": upload.status}


def _spool_path(upload_id: str) -> Path:
    directory = get_settings().work_path / "uploads"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{upload_id}.part"


@router.put("/uploads/{upload_id}/chunk")
async def upload_chunk(
    upload_id: str,
    token: str,
    request: Request,
    offset: int = 0,
    db: Session = Depends(get_db),
) -> dict:
    """Append one chunk. Send ``offset`` equal to the bytes received so far.

    The file is kept in a server-side spool and moved into storage on
    ``finalize``. A dropped connection resumes from the last confirmed offset.
    """
    upload = asset_service.find_upload_for_token(db, upload_id, token)
    limit = get_settings().max_upload_mb * 1024 * 1024
    spool = _spool_path(upload.id)
    current = spool.stat().st_size if spool.is_file() else 0
    if offset != current:
        raise bad_request(
            "offset_mismatch",
            f"Send offset {current}, the number of bytes the server holds.",
            {"expected_offset": current},
        )
    received = current
    with open(spool, "ab") as handle:
        async for chunk in request.stream():
            received += len(chunk)
            if received > limit:
                handle.close()
                spool.unlink(missing_ok=True)
                raise bad_request("file_too_large", "The file is larger than the allowed size.")
            handle.write(chunk)
    upload.received_size = received
    db.commit()
    return {"upload_id": upload.id, "received_size": received, "offset": received}


@router.get("/uploads/{upload_id}/status")
def upload_status(
    upload_id: str,
    token: str,
    db: Session = Depends(get_db),
) -> dict:
    upload = asset_service.find_upload_for_token(db, upload_id, token, allowed_statuses=("pending", "uploaded"))
    spool = _spool_path(upload.id)
    return {
        "upload_id": upload.id,
        "status": upload.status,
        "declared_size": upload.declared_size,
        "received_size": spool.stat().st_size if spool.is_file() else (upload.received_size or 0),
    }


@router.post("/uploads/{upload_id}/finalize")
def finalize_chunked_upload(
    upload_id: str,
    token: str,
    db: Session = Depends(get_db),
) -> dict:
    upload = asset_service.find_upload_for_token(db, upload_id, token)
    spool = _spool_path(upload.id)
    if not spool.is_file() or spool.stat().st_size == 0:
        raise bad_request("empty_upload", "No chunk was received.")
    with open(spool, "rb") as handle:
        asset_service.receive_content(db, upload, handle)
    spool.unlink(missing_ok=True)
    return {"upload_id": upload.id, "received_size": upload.received_size, "status": upload.status}


@router.post("/uploads/{upload_id}/complete", response_model=AssetOut, status_code=201)
def complete_upload(
    upload_id: str,
    token: str,
    db: Session = Depends(get_db),
) -> AssetOut:
    upload = asset_service.find_upload_for_token(db, upload_id, token, allowed_statuses=("uploaded",))
    asset = asset_service.complete_upload(db, upload)
    return AssetOut.model_validate(asset)


@router.get("/assets/{asset_id}", response_model=AssetOut)
def get_asset(
    asset_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AssetOut:
    asset = db.get(Asset, asset_id)
    if asset is None or asset.deleted_at is not None:
        raise not_found("Asset")
    from ..deps import workspace_for

    workspace_for(db, user, asset.workspace_id)
    return AssetOut.model_validate(asset)


@router.get("/assets/{asset_id}/content")
def download_asset(asset_id: str, token: str, db: Session = Depends(get_db)) -> FileResponse:
    try:
        payload = decode_token(token, get_settings().secret_key, purpose="download")
    except Exception:
        raise unauthorized("The download link is not valid.")
    if payload.get("sub") != asset_id:
        raise unauthorized("The download link does not match this asset.")
    asset = db.get(Asset, asset_id)
    if asset is None or asset.deleted_at is not None:
        raise not_found("Asset")
    from ..services import contact as contact_service

    contact_service.ensure_asset_downloadable(db, asset)
    storage = get_storage()
    if not storage.exists(asset.storage_key):
        raise not_found("Asset file")
    return FileResponse(
        storage.local_path(asset.storage_key),
        media_type=asset.mime_type or "application/octet-stream",
        filename=asset.original_filename or f"{asset.id}.bin",
    )


@router.get("/assets/{asset_id}/download-url")
def asset_download_url(
    asset_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    asset = db.get(Asset, asset_id)
    if asset is None or asset.deleted_at is not None:
        raise not_found("Asset")
    from ..deps import workspace_for
    from ..services import contact as contact_service

    workspace_for(db, user, asset.workspace_id)
    contact_service.ensure_asset_downloadable(db, asset)
    if asset.asset_type == "rendered_clip":
        from .. import audit
        from ..models import Clip

        clip = db.scalar(select(Clip).where(Clip.rendered_asset_id == asset.id))
        audit.record(
            db,
            workspace_id=asset.workspace_id,
            actor_user_id=user.id,
            action="clip.exported",
            resource_type="clip",
            resource_id=clip.id if clip else asset.id,
        )
        db.commit()
    url, expires_at = asset_service.sign_download(asset)
    return {"url": url, "expires_at": expires_at}


@router.delete("/assets/{asset_id}", status_code=204)
def delete_asset(
    asset_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    asset = db.get(Asset, asset_id)
    if asset is None or asset.deleted_at is not None:
        raise not_found("Asset")
    from ..deps import ensure_role, workspace_for

    principal: Principal = workspace_for(db, user, asset.workspace_id)
    ensure_role(principal, "editor")
    from ..db import utcnow

    get_storage().delete(asset.storage_key)
    asset.deleted_at = utcnow()
    asset.processing_status = "deleted"
    db.commit()
    from .. import audit

    audit.record(
        db,
        workspace_id=asset.workspace_id,
        actor_user_id=user.id,
        action="asset.deleted",
        resource_type="asset",
        resource_id=asset.id,
    )
    db.commit()

    _ = require_role

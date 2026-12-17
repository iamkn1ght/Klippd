"""Import routes: direct URL, YouTube metadata."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import Principal, require_role
from ..errors import ApiError
from ..jobs import enqueue
from ..schemas import ImportUrlIn, YoutubeRefIn, YoutubeRefOut
from ..services import imports as import_service
from ..services import projects as project_service

router = APIRouter()


@router.post("/workspaces/{workspace_id}/projects/{project_id}/imports/url", status_code=202)
def import_from_url(
    project_id: str,
    payload: ImportUrlIn,
    principal: Principal = Depends(require_role("editor")),
    db: Session = Depends(get_db),
) -> dict:
    project = project_service.get_project(db, principal.workspace.id, project_id)
    if not payload.rights_confirmed:
        raise ApiError(400, "rights_not_confirmed", "Confirm that you have permission to use this video.")
    try:
        import_service.validate_public_url(payload.url)
    except import_service.ImportError_ as exc:
        raise ApiError(400, exc.code, exc.message) from exc
    from ..constants import PROJECT_IMPORTING

    project.status = PROJECT_IMPORTING
    project.error_code = None
    project.error_message = None
    db.commit()
    job = enqueue(
        db,
        workspace_id=project.workspace_id,
        project_id=project.id,
        job_type="import_url",
        payload={"project_id": project.id, "url": payload.url.strip()},
    )
    return {"job_id": job.id, "status": job.status, "message": "The worker will download the video."}


@router.post(
    "/workspaces/{workspace_id}/projects/{project_id}/imports/youtube",
    response_model=YoutubeRefOut,
    status_code=status.HTTP_200_OK,
)
def import_youtube_ref(
    project_id: str,
    payload: YoutubeRefIn,
    principal: Principal = Depends(require_role("editor")),
    db: Session = Depends(get_db),
) -> YoutubeRefOut:
    _ = project_service.get_project(db, principal.workspace.id, project_id)
    try:
        metadata = import_service.fetch_youtube_metadata(payload.url)
    except import_service.ImportError_ as exc:
        raise ApiError(400, exc.code, exc.message) from exc
    return YoutubeRefOut(**metadata)


@router.get("/workspaces/{workspace_id}/imports/options")
def import_options(principal: Principal = Depends(require_role("viewer"))) -> dict:
    settings = get_settings()
    _ = principal
    return {
        "direct_url": True,
        "google_drive": {
            "enabled": bool(settings.google_client_id and settings.google_api_key),
            "client_id": settings.google_client_id or None,
            "api_key": settings.google_api_key or None,
            "project_number": settings.google_project_number or None,
            "scope": "https://www.googleapis.com/auth/drive.file",
        },
        "youtube_ref": {
            "enabled": bool(settings.youtube_api_key),
            "note": "Metadata only. YouTube does not provide the video file.",
        },
    }

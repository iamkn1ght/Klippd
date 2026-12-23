"""Projects, uploads, processing status, candidates and project clips."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..constants import PROJECT_ARCHIVED, PROJECT_FAILED, PROJECT_IMPORTING
from ..db import get_db
from ..deps import Principal, require_role
from ..errors import conflict, not_found
from ..jobs import enqueue, project_jobs
from ..models import Clip, ClipCandidate, ProcessingJob, Project, Transcript
from ..schemas import (
    AssetOut,
    CandidateOut,
    ClipOut,
    ConfirmIn,
    JobOut,
    ProcessingOut,
    ProjectCreateIn,
    ProjectListOut,
    ProjectOut,
    ProjectPatchIn,
    TranscriptIn,
    TranscriptOut,
    TranscriptSegmentIn,
    UploadInitIn,
    UploadOut,
)
from ..services import assets as asset_service
from ..services import clips as clip_service
from ..services import projects as project_service
from ..services import transcript as transcript_service

router = APIRouter()


@router.post("/workspaces/{workspace_id}/projects", response_model=ProjectOut, status_code=201)
def create_project(
    payload: ProjectCreateIn,
    principal: Principal = Depends(require_role("editor")),
    db: Session = Depends(get_db),
) -> ProjectOut:
    if payload.campaign_id:
        from ..services import campaigns as campaign_service

        campaign_service.get_campaign(db, principal.workspace.id, payload.campaign_id)
    project = project_service.create_project(
        db,
        workspace_id=principal.workspace.id,
        user_id=principal.user.id,
        title=payload.title.strip(),
        description=payload.description,
        campaign_id=payload.campaign_id,
    )
    return ProjectOut.from_row(project)


@router.get("/workspaces/{workspace_id}/projects", response_model=ProjectListOut)
def list_projects(
    status: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> ProjectListOut:
    rows, total = project_service.list_projects(
        db, principal.workspace.id, status=status, limit=limit, offset=offset
    )
    return ProjectListOut(
        items=[ProjectOut.from_row(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/workspaces/{workspace_id}/projects/{project_id}", response_model=ProjectOut)
def get_project(
    project_id: str,
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> ProjectOut:
    project = project_service.get_project(db, principal.workspace.id, project_id)
    return ProjectOut.from_row(project)


@router.patch("/workspaces/{workspace_id}/projects/{project_id}", response_model=ProjectOut)
def patch_project(
    project_id: str,
    payload: ProjectPatchIn,
    principal: Principal = Depends(require_role("editor")),
    db: Session = Depends(get_db),
) -> ProjectOut:
    project = project_service.get_project(db, principal.workspace.id, project_id)
    settings = payload.settings.model_dump() if payload.settings else None
    campaign_set = "campaign_id" in payload.model_fields_set
    if campaign_set and payload.campaign_id:
        from ..services import campaigns as campaign_service

        campaign_service.get_campaign(db, principal.workspace.id, payload.campaign_id)
    project = project_service.update_project(
        db,
        project,
        title=payload.title,
        description=payload.description,
        settings=settings,
        campaign_id=payload.campaign_id,
        campaign_set=campaign_set,
    )
    return ProjectOut.from_row(project)


@router.delete("/workspaces/{workspace_id}/projects/{project_id}", response_model=ProjectOut)
def archive_project(
    project_id: str,
    principal: Principal = Depends(require_role("editor")),
    db: Session = Depends(get_db),
) -> ProjectOut:
    project = project_service.get_project(db, principal.workspace.id, project_id)
    if project.status == PROJECT_ARCHIVED:
        return ProjectOut.from_row(project)
    project_service.archive_project(db, project)
    return ProjectOut.from_row(project)


@router.get("/workspaces/{workspace_id}/projects/{project_id}/export-pack")
def export_pack(
    project_id: str,
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> Response:
    """One zip with each rendered clip, its caption text and the rule results."""
    from ..services import exports as export_service

    project = project_service.get_project(db, principal.workspace.id, project_id)
    from ..services import contact as contact_service

    suspended_reason = contact_service.project_suspension_reason(project)
    if suspended_reason:
        raise contact_service.suspension_error(suspended_reason)
    data, info = export_service.build_pack(db, project)
    from .. import audit
    from ..config import get_settings
    from ..services import privacy

    settings = get_settings()
    if (
        settings.auto_delete_source_after_export
        and principal.role in {"owner", "admin", "editor"}
    ):
        result = privacy.delete_project_source(db, project)
        if result["assets_removed"]:
            info["source_deleted"] = True
            audit.record(
                db,
                workspace_id=principal.workspace.id,
                actor_user_id=principal.user.id,
                action="project.source_deleted",
                resource_type="project",
                resource_id=project.id,
                metadata={**result, "automatic": True, "reason": "export_pack"},
            )
            db.commit()
    # Proof that this user exported a clip pack; a review needs one export.
    audit.record(
        db,
        workspace_id=principal.workspace.id,
        actor_user_id=principal.user.id,
        action="project.exported",
        resource_type="project",
        resource_id=project.id,
        metadata={"clips": info.get("clips", 0), "total": info.get("total", 0)},
    )
    db.commit()
    filename = f"klippd-pack-{project.id[:8]}.zip"
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/workspaces/{workspace_id}/projects/{project_id}/delete-source")
def delete_source(
    project_id: str,
    payload: ConfirmIn,
    principal: Principal = Depends(require_role("editor")),
    db: Session = Depends(get_db),
) -> dict:
    """Delete the source video, proxy, audio and transcript. Rendered clips stay."""
    from .. import audit
    from ..services import privacy

    _ = payload
    project = project_service.get_project(db, principal.workspace.id, project_id)
    result = privacy.delete_project_source(db, project)
    audit.record(
        db,
        workspace_id=principal.workspace.id,
        actor_user_id=principal.user.id,
        action="project.source_deleted",
        resource_type="project",
        resource_id=project.id,
        metadata=result,
    )
    db.commit()
    return {"deleted": True, "project_id": project.id, **result}


# ----------------------------------------------------------------- uploads
@router.post(
    "/workspaces/{workspace_id}/projects/{project_id}/uploads",
    response_model=UploadOut,
    status_code=201,
)
def create_upload(
    project_id: str,
    payload: UploadInitIn,
    principal: Principal = Depends(require_role("editor")),
    db: Session = Depends(get_db),
) -> UploadOut:
    project = project_service.get_project(db, principal.workspace.id, project_id)
    upload, url = asset_service.init_upload(
        db,
        project=project,
        user=principal.user,
        filename=payload.filename,
        mime_type=payload.mime_type,
        size=payload.size,
        rights_confirmed=payload.rights_confirmed,
    )
    return UploadOut(
        upload_id=upload.id,
        upload_url=url,
        expires_at=upload.expires_at,
        max_bytes=payload.size,
    )


# -------------------------------------------------------------- processing
@router.post("/workspaces/{workspace_id}/projects/{project_id}/analysis", response_model=ProcessingOut)
def start_analysis(
    project_id: str,
    principal: Principal = Depends(require_role("editor")),
    db: Session = Depends(get_db),
) -> ProcessingOut:
    project = project_service.get_project(db, principal.workspace.id, project_id)
    source = asset_service.source_asset_for_project(db, project.id)
    if source is None:
        raise conflict("no_source", "Upload a source video before running analysis.")
    if project.status == PROJECT_IMPORTING:
        raise conflict("upload_incomplete", "The upload has not finished yet.")
    if project.status == PROJECT_FAILED:
        project.status = "queued"
        project.error_code = None
        project.error_message = None
        db.commit()

    transcript = db.scalar(
        select(Transcript).where(Transcript.asset_id == source.id).order_by(Transcript.created_at.desc())
    )
    if transcript is None:
        # Nothing to analyse yet; the normal pipeline handles this after upload.
        raise conflict("transcript_missing", "The video has not been transcribed yet.")
    enqueue(
        db,
        workspace_id=project.workspace_id,
        project_id=project.id,
        asset_id=source.id,
        job_type="analyse",
        payload={"asset_id": source.id, "transcript_id": transcript.id},
        idempotency_key=None,
    )
    return _processing_out(db, project)


@router.post(
    "/workspaces/{workspace_id}/projects/{project_id}/transcript",
    response_model=TranscriptOut,
    status_code=201,
)
def add_transcript(
    project_id: str,
    payload: TranscriptIn,
    principal: Principal = Depends(require_role("editor")),
    db: Session = Depends(get_db),
) -> TranscriptOut:
    """Add a user-supplied transcript and start the analysis step."""
    project = project_service.get_project(db, principal.workspace.id, project_id)
    transcript_service.save_manual_transcript(
        db,
        project,
        [segment.model_dump() for segment in payload.segments],
        language=payload.language,
    )
    transcript, rows = transcript_service.latest_transcript(db, project)
    assert transcript is not None
    return TranscriptOut(
        id=transcript.id,
        provider=transcript.provider,
        language=transcript.language,
        status=transcript.status,
        segments=[
            TranscriptSegmentIn(start_ms=row.start_ms, end_ms=row.end_ms, text=row.text)
            for row in rows
        ],
    )


@router.get(
    "/workspaces/{workspace_id}/projects/{project_id}/transcript",
    response_model=TranscriptOut | None,
)
def get_transcript(
    project_id: str,
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> TranscriptOut | None:
    project = project_service.get_project(db, principal.workspace.id, project_id)
    transcript, segments = transcript_service.latest_transcript(db, project)
    if transcript is None:
        return None
    return TranscriptOut(
        id=transcript.id,
        provider=transcript.provider,
        language=transcript.language,
        status=transcript.status,
        segments=[
            TranscriptSegmentIn(start_ms=row.start_ms, end_ms=row.end_ms, text=row.text)
            for row in segments
        ],
    )


@router.get("/workspaces/{workspace_id}/projects/{project_id}/processing", response_model=ProcessingOut)
def get_processing(
    project_id: str,
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> ProcessingOut:
    project = project_service.get_project(db, principal.workspace.id, project_id)
    return _processing_out(db, project)


def _processing_out(db: Session, project: Project) -> ProcessingOut:
    from ..config import get_settings

    jobs = project_jobs(db, project.id)
    return ProcessingOut(
        project_id=project.id,
        status=project.status,
        stages=[JobOut.model_validate(job) for job in jobs],
        error_code=project.error_code,
        error_message=project.error_message,
        auto_delete_source_after_export=get_settings().auto_delete_source_after_export,
    )


# ------------------------------------------------------------ candidates
@router.get(
    "/workspaces/{workspace_id}/projects/{project_id}/candidates",
    response_model=list[CandidateOut],
)
def list_candidates(
    project_id: str,
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> list[CandidateOut]:
    project = project_service.get_project(db, principal.workspace.id, project_id)
    rows = clip_service.list_candidates(db, project.id)
    return [CandidateOut.model_validate(row) for row in rows]


@router.get(
    "/workspaces/{workspace_id}/projects/{project_id}/clips",
    response_model=list[ClipOut],
)
def list_clips(
    project_id: str,
    status: str | None = Query(default=None, max_length=30),
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> list[ClipOut]:
    project = project_service.get_project(db, principal.workspace.id, project_id)
    rows = clip_service.list_clips(db, project.id, status=status)
    return [ClipOut.model_validate(row) for row in rows]


@router.get(
    "/workspaces/{workspace_id}/projects/{project_id}/review-summary",
)
def review_summary(
    project_id: str,
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> dict:
    project = project_service.get_project(db, principal.workspace.id, project_id)
    return clip_service.clip_counts(db, project.id)


_ = (AssetOut, Clip, ClipCandidate, ProcessingJob, not_found)

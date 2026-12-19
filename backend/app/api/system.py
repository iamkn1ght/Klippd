"""Operational endpoints: queue depth, worker health, sync freshness."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import Principal, require_role
from ..models import ProcessingJob
from ..monitoring import publishing_stats, queue_stats, sync_freshness, system_status, worker_stats
from ..schemas import JobOut

router = APIRouter()


@router.get("/workspaces/{workspace_id}/system/status")
def status(
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> dict:
    workspace_scoped = {
        "queue": queue_stats(db, principal.workspace.id),
        "workers": worker_stats(db),
        "publishing": publishing_stats(db, principal.workspace.id),
        "sync": sync_freshness(db, principal.workspace.id),
        "storage_provider": get_settings().storage_provider,
        "rate_limit_enabled": get_settings().rate_limit_enabled,
        "retention": {
            "media_days": get_settings().retention_days,
            "job_days": get_settings().retention_job_days,
            "audit_log_days": get_settings().retention_audit_log_days,
            "contact_request_days": get_settings().contact_retention_days,
        },
    }
    return workspace_scoped


@router.get("/workspaces/{workspace_id}/system/status/global")
def global_status(
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> dict:
    _ = principal
    return system_status(db)


@router.get("/workspaces/{workspace_id}/system/jobs", response_model=list[JobOut])
def recent_jobs(
    limit: int = 50,
    status_filter: str | None = Query(default=None, alias="status", max_length=20),
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> list[JobOut]:
    """Jobs for this workspace only. A user never sees another workspace."""
    statement = select(ProcessingJob).where(ProcessingJob.workspace_id == principal.workspace.id)
    if status_filter:
        statement = statement.where(ProcessingJob.status == status_filter)
    rows = list(
        db.scalars(
            statement.order_by(ProcessingJob.created_at.desc()).limit(max(1, min(limit, 200)))
        )
    )
    return [JobOut.model_validate(row) for row in rows]


@router.post("/workspaces/{workspace_id}/system/jobs/{job_id}/retry", response_model=JobOut)
def retry_workspace_job(
    job_id: str,
    principal: Principal = Depends(require_role("editor")),
    db: Session = Depends(get_db),
) -> JobOut:
    """Retry a failed job in this workspace. The user owns this work."""
    job = db.get(ProcessingJob, job_id)
    if job is None or job.workspace_id != principal.workspace.id:
        from ..errors import not_found

        raise not_found("Job")
    if job.status != "failed":
        from ..errors import bad_request

        raise bad_request("job_not_failed", "Only a failed job can be retried.")
    job.status = "pending"
    job.next_attempt_at = None
    job.error_code = None
    job.error_message = None
    job.completed_at = None
    job.progress = 0
    db.commit()
    return JobOut.model_validate(job)

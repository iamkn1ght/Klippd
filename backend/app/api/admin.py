"""Staff-only operations area.

A staff user sees the whole server. A normal user never reaches these routes.
"""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..constants import JOB_FAILED, JOB_PENDING, JOB_RETRYING, JOB_RUNNING
from ..db import get_db, utcnow
from ..deps import current_staff
from ..errors import bad_request, not_found
from ..models import ContactRequest, ProcessingJob, User, Workspace, WorkspaceMember
from ..monitoring import system_status
from ..schemas import (
    AdminContactOut,
    AdminContactPatchIn,
    AdminJobOut,
    AdminStaffMediaAccessOut,
    AdminUserOut,
    ReverseSuspensionIn,
    StaffMediaAccessIn,
    StaffMediaAccessOut,
    StaffPatchIn,
    SuspendTargetIn,
    SuspensionOut,
)
from ..services import contact as contact_service
from ..services.assets import storage_status

router = APIRouter()


def _admin_job(db: Session, job: ProcessingJob) -> AdminJobOut:
    workspace = db.get(Workspace, job.workspace_id)
    return AdminJobOut(
        id=job.id,
        workspace_id=job.workspace_id,
        workspace_name=workspace.name if workspace else None,
        project_id=job.project_id,
        job_type=job.job_type,
        status=job.status,
        attempt_count=job.attempt_count,
        error_code=job.error_code,
        error_message=job.error_message,
        created_at=job.created_at,
        started_at=job.started_at,
    )


@router.get("/admin/status")
def admin_status(
    _: User = Depends(current_staff),
    db: Session = Depends(get_db),
) -> dict:
    status = system_status(db)
    now = utcnow()
    stuck_after = now - timedelta(hours=1)
    stuck = list(
        db.scalars(
            select(ProcessingJob)
            .where(
                ProcessingJob.status == JOB_RUNNING,
                or_(ProcessingJob.started_at.is_(None), ProcessingJob.started_at < stuck_after),
            )
            .order_by(ProcessingJob.created_at)
            .limit(20)
        )
    )
    failed = list(
        db.scalars(
            select(ProcessingJob)
            .where(ProcessingJob.status == JOB_FAILED)
            .order_by(ProcessingJob.created_at.desc())
            .limit(20)
        )
    )
    users = db.scalar(select(func.count()).select_from(User)) or 0
    workspaces = db.scalar(select(func.count()).select_from(Workspace)) or 0
    status.update(
        {
            "users": int(users),
            "workspaces": int(workspaces),
            "storage": storage_status(db),
            "stuck_jobs": [_admin_job(db, job).model_dump(mode="json") for job in stuck],
            "failed_jobs": [_admin_job(db, job).model_dump(mode="json") for job in failed],
            "staff_media_access": [
                AdminStaffMediaAccessOut(**item).model_dump(mode="json")
                for item in contact_service.list_staff_media_access(db, limit=25)
            ],
        }
    )
    return status


@router.get("/admin/jobs", response_model=list[AdminJobOut])
def admin_jobs(
    status: str | None = Query(default=None, max_length=20),
    limit: int = Query(default=50, ge=1, le=200),
    _: User = Depends(current_staff),
    db: Session = Depends(get_db),
) -> list[AdminJobOut]:
    statement = select(ProcessingJob)
    if status:
        statement = statement.where(ProcessingJob.status == status)
    rows = list(db.scalars(statement.order_by(ProcessingJob.created_at.desc()).limit(limit)))
    return [_admin_job(db, job) for job in rows]


@router.post("/admin/jobs/{job_id}/retry", response_model=AdminJobOut)
def admin_retry_job(
    job_id: str,
    _: User = Depends(current_staff),
    db: Session = Depends(get_db),
) -> AdminJobOut:
    job = db.get(ProcessingJob, job_id)
    if job is None:
        raise not_found("Job")
    if job.status not in {JOB_FAILED, JOB_RUNNING}:
        raise bad_request("job_not_failed", "Only a failed or stuck job can be retried.")
    job.status = JOB_PENDING
    job.next_attempt_at = None
    job.error_code = None
    job.error_message = None
    job.completed_at = None
    job.progress = 0
    db.commit()
    return _admin_job(db, job)


@router.get("/admin/users", response_model=list[AdminUserOut])
def admin_users(
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=25, ge=1, le=100),
    _: User = Depends(current_staff),
    db: Session = Depends(get_db),
) -> list[AdminUserOut]:
    statement = select(User)
    if q:
        needle = f"%{q.strip().lower()}%"
        statement = statement.where(
            or_(func.lower(User.email).like(needle), func.lower(User.display_name).like(needle))
        )
    rows = list(db.scalars(statement.order_by(User.created_at.desc()).limit(limit)))
    result = []
    for user in rows:
        count = db.scalar(
            select(func.count()).select_from(WorkspaceMember).where(WorkspaceMember.user_id == user.id)
        )
        result.append(
            AdminUserOut(
                id=user.id,
                email=user.email,
                display_name=user.display_name,
                is_staff=user.is_staff,
                deleted_at=user.deleted_at,
                created_at=user.created_at,
                workspaces=int(count or 0),
            )
        )
    return result


@router.patch("/admin/users/{user_id}/staff", response_model=AdminUserOut)
def admin_set_staff(
    user_id: str,
    payload: StaffPatchIn,
    staff: User = Depends(current_staff),
    db: Session = Depends(get_db),
) -> AdminUserOut:
    user = db.get(User, user_id)
    if user is None:
        raise not_found("User")
    if user.id == staff.id and not payload.is_staff:
        raise bad_request("cannot_demote_self", "You cannot remove your own staff access.")
    user.is_staff = payload.is_staff
    db.commit()
    count = db.scalar(
        select(func.count()).select_from(WorkspaceMember).where(WorkspaceMember.user_id == user.id)
    )
    return AdminUserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        is_staff=user.is_staff,
        deleted_at=user.deleted_at,
        created_at=user.created_at,
        workspaces=int(count or 0),
    )


@router.get("/admin/contact-requests", response_model=list[AdminContactOut])
def admin_contact_requests(
    type_filter: str | None = Query(default=None, alias="type", max_length=20),
    status: str | None = Query(default=None, max_length=20),
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=100, ge=1, le=200),
    _: User = Depends(current_staff),
    db: Session = Depends(get_db),
) -> list[AdminContactOut]:
    rows = contact_service.list_requests(
        db, type_filter=type_filter, status=status, q=q, limit=limit
    )
    return [AdminContactOut(**contact_service.serialize_admin_request(db, row)) for row in rows]


@router.get("/admin/contact-requests/{request_id}", response_model=AdminContactOut)
def admin_contact_request_detail(
    request_id: str,
    _: User = Depends(current_staff),
    db: Session = Depends(get_db),
) -> AdminContactOut:
    row = db.get(ContactRequest, request_id)
    if row is None:
        raise not_found("Contact request")
    return AdminContactOut(**contact_service.serialize_admin_request(db, row))


@router.patch("/admin/contact-requests/{request_id}", response_model=AdminContactOut)
def admin_patch_contact_request(
    request_id: str,
    payload: AdminContactPatchIn,
    staff: User = Depends(current_staff),
    db: Session = Depends(get_db),
) -> AdminContactOut:
    row = db.get(ContactRequest, request_id)
    if row is None:
        raise not_found("Contact request")
    row = contact_service.update_request(db, row, staff, payload)
    return AdminContactOut(**contact_service.serialize_admin_request(db, row))


@router.post("/admin/contact-requests/{request_id}/suspend", response_model=SuspensionOut)
def admin_suspend_for_request(
    request_id: str,
    payload: SuspendTargetIn,
    staff: User = Depends(current_staff),
    db: Session = Depends(get_db),
) -> SuspensionOut:
    row = db.get(ContactRequest, request_id)
    if row is None:
        raise not_found("Contact request")
    data = contact_service.suspend_target(
        db, row, staff, payload.target_type, payload.target_id, payload.reason
    )
    return SuspensionOut(**data)


@router.post("/admin/contact-requests/{request_id}/reverse-suspension", response_model=SuspensionOut)
def admin_reverse_suspension_for_request(
    request_id: str,
    payload: ReverseSuspensionIn,
    staff: User = Depends(current_staff),
    db: Session = Depends(get_db),
) -> SuspensionOut:
    row = db.get(ContactRequest, request_id)
    if row is None:
        raise not_found("Contact request")
    data = contact_service.reverse_suspension(
        db, row, staff, payload.target_type, payload.target_id, payload.reason
    )
    return SuspensionOut(**data)


@router.post("/admin/assets/{asset_id}/access", response_model=StaffMediaAccessOut)
def admin_staff_media_access(
    asset_id: str,
    payload: StaffMediaAccessIn,
    staff: User = Depends(current_staff),
    db: Session = Depends(get_db),
) -> StaffMediaAccessOut:
    data = contact_service.staff_media_access(db, staff, asset_id, payload.reason)
    return StaffMediaAccessOut(**data)


_ = (JOB_RETRYING,)

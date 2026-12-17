"""Durable background job records and the claim/complete helpers."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .config import get_settings
from .constants import (
    JOB_FAILED,
    JOB_PENDING,
    JOB_RETRYING,
    JOB_RUNNING,
    JOB_SUCCEEDED,
    PROJECT_ANALYSING,
    PROJECT_ARCHIVED,
    PROJECT_FAILED,
    PROJECT_GENERATING,
    PROJECT_IMPORTING,
    PROJECT_READY_FOR_REVIEW,
)
from .db import utcnow
from .models import ProcessingJob, Project


def enqueue(
    db: Session,
    *,
    workspace_id: str,
    job_type: str,
    project_id: str | None = None,
    asset_id: str | None = None,
    payload: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    commit: bool = True,
) -> ProcessingJob:
    if idempotency_key:
        existing = db.scalar(select(ProcessingJob).where(ProcessingJob.idempotency_key == idempotency_key))
        if existing is not None:
            return existing
    job = ProcessingJob(
        workspace_id=workspace_id,
        project_id=project_id,
        asset_id=asset_id,
        job_type=job_type,
        status=JOB_PENDING,
        input_json=json.dumps(payload or {}, sort_keys=True),
        idempotency_key=idempotency_key,
    )
    db.add(job)
    db.flush()
    if commit:
        db.commit()
    return job


def claim_job(db: Session) -> ProcessingJob | None:
    now = utcnow()
    statement = (
        select(ProcessingJob)
        .where(
            ProcessingJob.status.in_([JOB_PENDING, JOB_RETRYING]),
            or_(ProcessingJob.next_attempt_at.is_(None), ProcessingJob.next_attempt_at <= now),
        )
        .order_by(ProcessingJob.created_at)
        .limit(1)
    )
    job = db.scalar(statement)
    if job is None:
        return None
    job.status = JOB_RUNNING
    job.attempt_count += 1
    job.started_at = job.started_at or now
    job.progress = 5
    job.error_code = None
    job.error_message = None
    db.commit()
    return job


def mark_succeeded(db: Session, job: ProcessingJob, output: dict[str, Any] | None = None) -> None:
    job.status = JOB_SUCCEEDED
    job.progress = 100
    job.completed_at = utcnow()
    job.output_json = json.dumps(output or {}, sort_keys=True, default=str)
    db.commit()


def mark_failed(
    db: Session,
    job: ProcessingJob,
    *,
    code: str,
    message: str,
    retryable: bool = False,
) -> str:
    settings = get_settings()
    now = utcnow()
    job.error_code = code
    job.error_message = message[:2000]
    if retryable and job.attempt_count < settings.job_max_attempts:
        job.status = JOB_RETRYING
        delay = settings.job_retry_base_seconds * (2 ** max(0, job.attempt_count - 1))
        job.next_attempt_at = now + timedelta(seconds=delay)
        db.commit()
        return job.status
    job.status = JOB_FAILED
    job.completed_at = now
    db.commit()
    return job.status


def cancel_job(db: Session, job: ProcessingJob) -> None:
    from .constants import JOB_CANCELLED

    job.status = JOB_CANCELLED
    job.completed_at = utcnow()
    db.commit()


def job_payload(job: ProcessingJob) -> dict[str, Any]:
    try:
        return json.loads(job.input_json or "{}")
    except json.JSONDecodeError:
        return {}


def project_jobs(db: Session, project_id: str) -> list[ProcessingJob]:
    return list(
        db.scalars(
            select(ProcessingJob).where(ProcessingJob.project_id == project_id).order_by(ProcessingJob.created_at)
        )
    )


def _active_job_exists(db: Session, project_id: str, exclude_job_id: str | None = None) -> bool:
    statement = select(ProcessingJob.id).where(
        ProcessingJob.project_id == project_id,
        ProcessingJob.status.in_([JOB_PENDING, JOB_RETRYING, JOB_RUNNING]),
    )
    if exclude_job_id:
        statement = statement.where(ProcessingJob.id != exclude_job_id)
    return db.scalar(statement.limit(1)) is not None


def reap_timed_out_jobs(db: Session) -> int:
    """Mark running jobs older than the timeout as failed, with a plain message."""
    settings = get_settings()
    cutoff = utcnow() - timedelta(seconds=settings.job_timeout_seconds)
    jobs = list(
        db.scalars(
            select(ProcessingJob).where(
                ProcessingJob.status == JOB_RUNNING,
                ProcessingJob.started_at.is_not(None),
                ProcessingJob.started_at < cutoff,
            )
        )
    )
    minutes = max(1, settings.job_timeout_seconds // 60)
    count = 0
    for job in jobs:
        message = f"This step did not finish within {minutes} minutes. Start it again."
        job.status = JOB_FAILED
        job.error_code = "job_timeout"
        job.error_message = message
        job.completed_at = utcnow()
        if job.project_id and not _active_job_exists(db, job.project_id, job.id):
            project = db.get(Project, job.project_id)
            if project is not None and project.status not in {PROJECT_ARCHIVED, PROJECT_READY_FOR_REVIEW}:
                project.status = PROJECT_FAILED
                project.error_code = "job_timeout"
                project.error_message = message
        db.commit()
        count += 1
    return count


def recover_stuck_projects(db: Session) -> int:
    """Fail a project left in an active state with no job running or waiting."""
    settings = get_settings()
    cutoff = utcnow() - timedelta(seconds=settings.job_timeout_seconds)
    projects = list(
        db.scalars(
            select(Project).where(
                Project.status.in_([PROJECT_IMPORTING, PROJECT_ANALYSING, PROJECT_GENERATING]),
                Project.updated_at < cutoff,
            )
        )
    )
    count = 0
    for project in projects:
        if _active_job_exists(db, project.id):
            continue
        project.status = PROJECT_FAILED
        project.error_code = "stuck"
        project.error_message = "The import stopped before it finished. Upload the source again."
        db.commit()
        count += 1
    return count

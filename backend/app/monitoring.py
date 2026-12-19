"""Health, queue depth and worker heartbeat reporting."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import get_settings
from .constants import (
    CONN_CONNECTED,
    POST_FAILED,
    POST_OUTCOME_UNKNOWN,
    POST_PUBLISHED,
    POST_QUEUED,
    POST_SCHEDULED,
)
from .db import to_utc, utcnow
from .models import (
    ProcessingJob,
    SocialConnection,
    SocialPost,
    SocialSyncJob,
    WorkerHeartbeat,
)


def record_heartbeat(db: Session, worker_name: str, processed_jobs: int) -> WorkerHeartbeat:
    row = db.scalar(select(WorkerHeartbeat).where(WorkerHeartbeat.worker_name == worker_name))
    if row is None:
        row = WorkerHeartbeat(worker_name=worker_name, started_at=utcnow())
        db.add(row)
    row.last_seen_at = utcnow()
    row.processed_jobs = processed_jobs
    db.commit()
    return row


def queue_stats(db: Session, workspace_id: str | None = None) -> dict:
    conditions = [] if workspace_id is None else [ProcessingJob.workspace_id == workspace_id]
    rows = db.execute(
        select(ProcessingJob.status, func.count())
        .where(*conditions)
        .group_by(ProcessingJob.status)
    ).all()
    counts = {status: int(count) for status, count in rows}
    oldest_pending = db.scalar(
        select(ProcessingJob.created_at)
        .where(
            *conditions,
            ProcessingJob.status.in_(["pending", "retrying"]),
        )
        .order_by(ProcessingJob.created_at)
        .limit(1)
    )
    oldest = to_utc(oldest_pending)
    return {
        "by_status": counts,
        "pending": counts.get("pending", 0) + counts.get("retrying", 0),
        "running": counts.get("running", 0),
        "failed": counts.get("failed", 0),
        "oldest_pending_at": oldest.isoformat() if oldest else None,
        "oldest_pending_age_seconds": int((utcnow() - oldest).total_seconds()) if oldest else None,
    }


def worker_stats(db: Session) -> dict:
    settings = get_settings()
    now = utcnow()
    rows = list(db.scalars(select(WorkerHeartbeat).order_by(WorkerHeartbeat.last_seen_at.desc())))
    workers = []
    for row in rows:
        seen = to_utc(row.last_seen_at)
        age = int((now - seen).total_seconds()) if seen else None
        workers.append(
            {
                "worker_name": row.worker_name,
                "last_seen_at": seen.isoformat() if seen else None,
                "age_seconds": age,
                "stale": age is None or age > settings.worker_stale_after_seconds,
                "processed_jobs": row.processed_jobs,
                "started_at": to_utc(row.started_at).isoformat() if row.started_at else None,
            }
        )
    return {
        "workers": workers,
        "active": sum(1 for worker in workers if not worker["stale"]),
        "stale_after_seconds": settings.worker_stale_after_seconds,
    }


def publishing_stats(db: Session, workspace_id: str | None = None) -> dict:
    conditions = [] if workspace_id is None else [SocialPost.workspace_id == workspace_id]
    rows = db.execute(
        select(SocialPost.status, func.count()).where(*conditions).group_by(SocialPost.status)
    ).all()
    counts = {status: int(count) for status, count in rows}
    return {
        "by_status": counts,
        "queued": counts.get(POST_QUEUED, 0) + counts.get(POST_SCHEDULED, 0),
        "failed": counts.get(POST_FAILED, 0),
        "outcome_unknown": counts.get(POST_OUTCOME_UNKNOWN, 0),
        "published": counts.get(POST_PUBLISHED, 0),
    }


def sync_freshness(db: Session, workspace_id: str | None = None) -> dict:
    connections = list(db.scalars(select(SocialConnection)))
    if workspace_id is not None:
        connections = [row for row in connections if row.workspace_id == workspace_id]
    now = utcnow()
    stale = []
    for connection in connections:
        if connection.connection_status != CONN_CONNECTED:
            continue
        last = to_utc(connection.last_successful_sync_at)
        if last is None or (now - last) > timedelta(hours=24):
            stale.append(
                {
                    "connection_id": connection.id,
                    "platform": connection.platform_key,
                    "account": connection.account_handle,
                    "last_successful_sync_at": last.isoformat() if last else None,
                }
            )
    recent_failures = db.scalar(
        select(func.count())
        .select_from(SocialSyncJob)
        .where(
            SocialSyncJob.status == "failed",
            SocialSyncJob.created_at >= now - timedelta(hours=24),
        )
    )
    return {
        "connected_accounts": sum(1 for row in connections if row.connection_status == CONN_CONNECTED),
        "stale_accounts": stale,
        "failed_syncs_last_24h": int(recent_failures or 0),
    }


def system_status(db: Session) -> dict:
    settings = get_settings()
    queue = queue_stats(db)
    workers = worker_stats(db)
    healthy = workers["active"] > 0 or queue["pending"] == 0
    return {
        "status": "ok" if healthy else "degraded",
        "env": settings.app_env,
        "storage_provider": settings.storage_provider,
        "rate_limit_enabled": settings.rate_limit_enabled,
        "queue": queue,
        "workers": workers,
        "publishing": publishing_stats(db),
        "sync": sync_freshness(db),
    }

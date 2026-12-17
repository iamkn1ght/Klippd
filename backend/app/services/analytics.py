"""Metric ingestion, snapshots and analytics queries.

A metric the platform does not return is stored as NULL and reported as
unavailable. It is never replaced by zero.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..constants import (
    CONN_CONNECTED,
    CONN_NEEDS_REAUTH,
    POST_PUBLISHED,
    SYNC_ACCOUNT_SNAPSHOT,
    SYNC_POST_METRICS,
)
from ..db import to_utc, utcnow
from ..errors import JobFailure, not_found
from ..jobs import enqueue, job_payload
from ..models import (
    Project,
    SocialAccountSnapshot,
    SocialConnection,
    SocialPost,
    SocialPostMetric,
    SocialSyncJob,
)
from ..providers.social import ProviderError, get_provider
from ..schemas import AccountAnalyticsOut, MetricSet, OverviewOut, PostMetricsOut
from .social import access_token_for, mark_needs_reauth

METRIC_NAMES = [
    "views",
    "reach",
    "impressions",
    "likes",
    "comments",
    "shares",
    "saves",
    "clicks",
    "average_watch_time_ms",
    "total_watch_time_ms",
    "completion_rate",
    "engagement_rate",
]
ACCOUNT_METRIC_NAMES = ["follower_count", "following_count", "post_count", "reach", "impressions", "views"]
STALE_AFTER = timedelta(hours=24)


def latest_metric(db: Session, post_id: str) -> SocialPostMetric | None:
    return db.scalar(
        select(SocialPostMetric)
        .where(SocialPostMetric.social_post_id == post_id)
        .order_by(SocialPostMetric.captured_at.desc())
        .limit(1)
    )


def metric_values(row: SocialPostMetric | None) -> MetricSet:
    if row is None:
        return MetricSet()
    return MetricSet(
        views=row.views,
        reach=row.reach,
        impressions=row.impressions,
        likes=row.likes,
        comments=row.comments,
        shares=row.shares,
        saves=row.saves,
        clicks=row.clicks,
        average_watch_time_ms=row.average_watch_time_ms,
        total_watch_time_ms=row.total_watch_time_ms,
        completion_rate=row.completion_rate,
        engagement_rate=row.engagement_rate,
    )


def post_metrics_out(db: Session, post: SocialPost) -> PostMetricsOut:
    row = latest_metric(db, post.id)
    values = metric_values(row)
    unavailable = [name for name in METRIC_NAMES if getattr(values, name) is None]
    note = None
    if row is not None:
        try:
            metadata = json.loads(row.availability_metadata_json or "{}")
            note = metadata.get("note")
        except json.JSONDecodeError:
            note = None
    return PostMetricsOut(
        social_post_id=post.id,
        captured_at=row.captured_at if row else None,
        metrics=values,
        unavailable=unavailable if row is not None else METRIC_NAMES,
        raw_available=bool(row and row.raw_metrics_json),
    )


def _apply_snapshot(
    db: Session,
    post: SocialPost,
    values: dict[str, Any],
    unavailable: list[str],
    raw: dict[str, Any],
    note: str | None,
) -> SocialPostMetric:
    row = SocialPostMetric(
        social_post_id=post.id,
        captured_at=utcnow(),
        raw_metrics_json=json.dumps(raw, default=str)[:4000] if raw else None,
        availability_metadata_json=json.dumps({"unavailable": unavailable, "note": note}),
    )
    for name in METRIC_NAMES:
        value = values.get(name)
        if value is None:
            continue
        try:
            setattr(row, name, float(value) if isinstance(value, float) else int(value))
        except (TypeError, ValueError):
            continue
    db.add(row)
    db.commit()
    return row


def sync_post_metrics(db: Session, post: SocialPost) -> SocialPostMetric:
    if post.status != POST_PUBLISHED or not post.platform_post_id:
        raise JobFailure("post_not_published", "Metrics are only available for published posts.", retryable=False)
    connection = db.get(SocialConnection, post.social_connection_id)
    if connection is None:
        raise JobFailure("connection_missing", "The connection for this post is missing.")
    if connection.connection_status == CONN_NEEDS_REAUTH:
        raise JobFailure(
            "connection_needs_reauthorization",
            "Reconnect this account to restore analytics.",
        )
    provider = get_provider(connection.platform_key)
    token = access_token_for(db, connection)
    try:
        snapshot = provider.fetch_post_metrics(access_token=token, platform_post_id=post.platform_post_id)
    except ProviderError as exc:
        raise JobFailure(exc.code, exc.message, retryable=exc.retryable) from exc
    return _apply_snapshot(db, post, snapshot.values, snapshot.unavailable, snapshot.raw, snapshot.note)


def sync_account_snapshot(db: Session, connection: SocialConnection) -> SocialAccountSnapshot:
    if connection.connection_status == CONN_NEEDS_REAUTH:
        raise JobFailure(
            "connection_needs_reauthorization",
            "Reconnect this account to restore analytics.",
        )
    provider = get_provider(connection.platform_key)
    token = access_token_for(db, connection)
    try:
        snapshot = provider.fetch_account_metrics(access_token=token)
    except ProviderError as exc:
        raise JobFailure(exc.code, exc.message, retryable=exc.retryable) from exc

    row = SocialAccountSnapshot(
        social_connection_id=connection.id,
        captured_at=utcnow(),
        raw_metrics_json=json.dumps(snapshot.raw, default=str)[:4000] if snapshot.raw else None,
        availability_metadata_json=json.dumps({"unavailable": snapshot.unavailable, "note": snapshot.note}),
    )
    for name in ACCOUNT_METRIC_NAMES:
        value = snapshot.values.get(name)
        if value is None:
            continue
        try:
            setattr(row, name, int(value))
        except (TypeError, ValueError):
            continue
    db.add(row)
    connection.last_successful_sync_at = utcnow()
    connection.last_error_code = None
    connection.last_error_message = None
    db.commit()
    return row


def handle_sync_metrics(db: Session, job) -> dict[str, Any]:
    payload = job_payload(job)
    sync_type = payload.get("sync_type")
    sync_job = SocialSyncJob(
        social_connection_id=payload.get("connection_id", ""),
        social_post_id=payload.get("social_post_id"),
        sync_type=sync_type or "unknown",
        status="running",
        attempt_count=1,
        started_at=utcnow(),
    )
    db.add(sync_job)
    db.commit()
    try:
        if sync_type == SYNC_POST_METRICS:
            post = db.get(SocialPost, payload.get("social_post_id"))
            if post is None:
                raise JobFailure("post_missing", "The publication record no longer exists.")
            row = sync_post_metrics(db, post)
            sync_job.status = "succeeded"
            sync_job.completed_at = utcnow()
            db.commit()
            return {"metric_id": row.id}
        if sync_type == SYNC_ACCOUNT_SNAPSHOT:
            connection = db.get(SocialConnection, payload.get("connection_id"))
            if connection is None:
                raise JobFailure("connection_missing", "The connection no longer exists.")
            row = sync_account_snapshot(db, connection)
            sync_job.status = "succeeded"
            sync_job.completed_at = utcnow()
            db.commit()
            return {"snapshot_id": row.id}
        raise JobFailure("unknown_sync_type", f"Unknown sync type: {sync_type}")
    except JobFailure as exc:
        sync_job.status = "failed"
        sync_job.last_error_code = exc.code
        sync_job.last_error_message = exc.message
        sync_job.completed_at = utcnow()
        db.commit()
        raise
    except ProviderError as exc:
        sync_job.status = "failed"
        sync_job.last_error_code = exc.code
        sync_job.last_error_message = exc.message
        sync_job.completed_at = utcnow()
        db.commit()
        raise JobFailure(exc.code, exc.message, retryable=exc.retryable) from exc


def enqueue_syncs_for_connection(db: Session, connection: SocialConnection, *, force: bool = False) -> int:
    if connection.connection_status != CONN_CONNECTED:
        return 0
    if not force and connection.last_successful_sync_at is not None:
        elapsed = utcnow() - to_utc(connection.last_successful_sync_at)
        if elapsed < timedelta(minutes=15):
            return 0
    created = 0
    enqueue(
        db,
        workspace_id=connection.workspace_id,
        job_type="sync_metrics",
        payload={"sync_type": SYNC_ACCOUNT_SNAPSHOT, "connection_id": connection.id},
        idempotency_key=f"account_snapshot:{connection.id}:{utcnow().strftime('%Y%m%d%H')}",
    )
    created += 1
    posts = list(
        db.scalars(
            select(SocialPost).where(
                SocialPost.social_connection_id == connection.id,
                SocialPost.status == POST_PUBLISHED,
                SocialPost.platform_post_id.is_not(None),
            )
        )
    )
    for post in posts:
        enqueue(
            db,
            workspace_id=connection.workspace_id,
            job_type="sync_metrics",
            payload={"sync_type": SYNC_POST_METRICS, "connection_id": connection.id, "social_post_id": post.id},
            idempotency_key=f"post_metrics:{post.id}:{utcnow().strftime('%Y%m%d%H')}",
        )
        created += 1
    return created


def _window(start: datetime | None, end: datetime | None) -> tuple[datetime, datetime]:
    end_dt = to_utc(end) or utcnow()
    start_dt = to_utc(start) or (end_dt - timedelta(days=28))
    return start_dt, end_dt


def overview(
    db: Session,
    workspace_id: str,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    platform: str | None = None,
) -> OverviewOut:
    start_dt, end_dt = _window(start, end)
    connections = list(
        db.scalars(select(SocialConnection).where(SocialConnection.workspace_id == workspace_id))
    )
    if platform:
        connections = [c for c in connections if c.platform_key == platform]

    posts = list(
        db.scalars(
            select(SocialPost).where(
                SocialPost.workspace_id == workspace_id,
                SocialPost.created_at >= start_dt,
                SocialPost.created_at <= end_dt,
            )
        )
    )
    if platform:
        posts = [p for p in posts if p.platform == platform]

    totals = {"views": None, "likes": None, "comments": None, "shares": None}
    available: set[str] = set()
    for post in posts:
        row = latest_metric(db, post.id)
        if row is None:
            continue
        for name in totals:
            value = getattr(row, name)
            if value is None:
                continue
            available.add(name)
            totals[name] = (totals[name] or 0) + int(value)

    notes = []
    if not posts:
        notes.append("No posts were created in this date range.")
    if any(post.status == POST_PUBLISHED for post in posts) and not available:
        notes.append("Metrics have not synced yet for these posts.")
    notes.append("A missing metric means the platform does not expose it, not that it is zero.")

    return OverviewOut(
        range_start=start_dt,
        range_end=end_dt,
        total_posts=len(posts),
        published_posts=sum(1 for post in posts if post.status == POST_PUBLISHED),
        total_views=totals["views"],
        total_likes=totals["likes"],
        total_comments=totals["comments"],
        total_shares=totals["shares"],
        accounts=len(connections),
        connections_needing_attention=sum(
            1 for c in connections if c.connection_status in {CONN_NEEDS_REAUTH, "error"}
        ),
        metrics_available=sorted(available),
        unavailable_notes=notes,
    )


def account_analytics(
    db: Session,
    connection: SocialConnection,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
) -> AccountAnalyticsOut:
    start_dt, end_dt = _window(start, end)
    rows = list(
        db.scalars(
            select(SocialAccountSnapshot)
            .where(
                SocialAccountSnapshot.social_connection_id == connection.id,
                SocialAccountSnapshot.captured_at >= start_dt,
                SocialAccountSnapshot.captured_at <= end_dt,
            )
            .order_by(SocialAccountSnapshot.captured_at)
        )
    )
    series = [
        {
            "captured_at": to_utc(row.captured_at).isoformat() if row.captured_at else None,
            "follower_count": row.follower_count,
            "views": row.views,
            "likes": row.likes,
            "comments": row.comments,
            "shares": row.shares,
        }
        for row in rows
    ]
    followers = [row.follower_count for row in rows if row.follower_count is not None]
    current = followers[-1] if followers else None
    change = (followers[-1] - followers[0]) if len(followers) >= 2 else None
    last_sync = to_utc(connection.last_successful_sync_at)
    return AccountAnalyticsOut(
        connection_id=connection.id,
        platform=connection.platform_key,
        account_handle=connection.account_handle,
        current_followers=current,
        follower_change=change,
        range_start=start_dt,
        range_end=end_dt,
        series=series,
        last_successful_sync_at=last_sync,
        stale=bool(last_sync is None or (utcnow() - last_sync) > STALE_AFTER),
    )


def export_rows(
    db: Session,
    workspace_id: str,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[dict[str, Any]]:
    start_dt, end_dt = _window(start, end)
    posts = list(
        db.scalars(
            select(SocialPost).where(
                SocialPost.workspace_id == workspace_id,
                SocialPost.created_at >= start_dt,
                SocialPost.created_at <= end_dt,
            )
        )
    )
    rows: list[dict[str, Any]] = []
    for post in posts:
        metric = latest_metric(db, post.id)
        clip_title = None
        project_title = None
        from ..models import Clip

        clip = db.get(Clip, post.clip_id)
        if clip is not None:
            clip_title = clip.title
            project = db.get(Project, clip.project_id)
            project_title = project.title if project else None
        rows.append(
            {
                "social_post_id": post.id,
                "platform": post.platform,
                "status": post.status,
                "published_at": to_utc(post.published_at).isoformat() if post.published_at else None,
                "platform_post_url": post.platform_post_url,
                "clip_title": clip_title,
                "project_title": project_title,
                "captured_at": to_utc(metric.captured_at).isoformat() if metric and metric.captured_at else None,
                **{name: (getattr(metric, name) if metric else None) for name in METRIC_NAMES},
            }
        )
    return rows


def post_for_workspace(db: Session, workspace_id: str, post_id: str) -> SocialPost:
    post = db.get(SocialPost, post_id)
    if post is None or post.workspace_id != workspace_id:
        raise not_found("Publication")
    return post


_ = timezone

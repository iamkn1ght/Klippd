"""Analytics endpoints."""

from __future__ import annotations

import csv
import io
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import Principal, current_user, ensure_role, require_role, workspace_for
from ..errors import ApiError, not_found
from ..models import SocialPost, User
from ..schemas import AccountAnalyticsOut, OverviewOut, PostMetricsOut
from ..services import analytics, social

router = APIRouter()


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ApiError(400, "invalid_date", "Use an ISO 8601 date, for example 2026-01-31.") from None


@router.get("/workspaces/{workspace_id}/analytics/overview", response_model=OverviewOut)
def overview(
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    platform: str | None = Query(default=None, max_length=40),
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> OverviewOut:
    return analytics.overview(db, principal.workspace.id, start=_parse(start), end=_parse(end), platform=platform)


@router.get("/workspaces/{workspace_id}/analytics/accounts", response_model=list[AccountAnalyticsOut])
def account_analytics(
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> list[AccountAnalyticsOut]:
    connections = social.list_connections(db, principal.workspace.id)
    return [
        analytics.account_analytics(db, connection, start=_parse(start), end=_parse(end))
        for connection in connections
    ]


@router.get("/workspaces/{workspace_id}/analytics/export")
def export_analytics(
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    rows = analytics.export_rows(db, principal.workspace.id, start=_parse(start), end=_parse(end))
    buffer = io.StringIO()
    columns = [
        "social_post_id",
        "platform",
        "status",
        "published_at",
        "platform_post_url",
        "clip_title",
        "project_title",
        "captured_at",
        *analytics.METRIC_NAMES,
    ]
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    buffer.seek(0)
    from .. import audit

    audit.record(
        db,
        workspace_id=principal.workspace.id,
        actor_user_id=principal.user.id,
        action="analytics.exported",
        resource_type="workspace",
        resource_id=principal.workspace.id,
        metadata={"rows": len(rows)},
    )
    db.commit()
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="klippd-analytics.csv"'},
    )


@router.get("/social-posts/{post_id}/metrics", response_model=PostMetricsOut)
def post_metrics(
    post_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PostMetricsOut:
    post = db.get(SocialPost, post_id)
    if post is None:
        raise not_found("Publication")
    principal = workspace_for(db, user, post.workspace_id)
    ensure_role(principal, "viewer")
    return analytics.post_metrics_out(db, post)


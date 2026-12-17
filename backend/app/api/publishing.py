"""Publishing queue, capabilities and publication actions."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import Principal, current_user, ensure_role, require_role, workspace_for
from ..errors import not_found
from ..models import SocialPost, User
from ..schemas import PublishPreviewOut, ResolveOutcomeIn, SocialPostOut
from ..services import publishing, social

router = APIRouter()


@router.get("/workspaces/{workspace_id}/publishing/capabilities")
def capabilities(
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> dict:
    platforms = social.list_platforms()
    connections = social.list_connections(db, principal.workspace.id)
    return {
        "platforms": platforms,
        "connections": [social.connection_out(connection).model_dump(mode="json") for connection in connections],
        "notes": [
            "Publishing capability depends on the platform app review status and the account type.",
            "A platform not listed as configured cannot publish from this server.",
        ],
    }


@router.get("/social-posts", response_model=list[SocialPostOut])
def list_posts(
    workspace_id: str,
    status: str | None = Query(default=None, max_length=30),
    clip_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[SocialPostOut]:
    workspace_for(db, user, workspace_id)
    rows = publishing.list_posts(db, workspace_id, status=status, clip_id=clip_id, limit=limit, offset=offset)
    return [SocialPostOut.from_row(row) for row in rows]


def _post_scope(db: Session, user: User, post_id: str, minimum: str = "viewer"):
    post = db.get(SocialPost, post_id)
    if post is None:
        raise not_found("Publication")
    principal = workspace_for(db, user, post.workspace_id)
    ensure_role(principal, minimum)
    return post, principal


@router.get("/social-posts/{post_id}", response_model=SocialPostOut)
def get_post(
    post_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SocialPostOut:
    post, _ = _post_scope(db, user, post_id)
    return SocialPostOut.from_row(post)


@router.post("/social-posts/{post_id}/cancel", response_model=SocialPostOut)
def cancel_post(
    post_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SocialPostOut:
    post, principal = _post_scope(db, user, post_id, "editor")
    post = publishing.cancel(db, post, principal.user)
    return SocialPostOut.from_row(post)


@router.post("/social-posts/{post_id}/retry", response_model=SocialPostOut)
def retry_post(
    post_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SocialPostOut:
    post, principal = _post_scope(db, user, post_id, "editor")
    post = publishing.retry(db, post, principal.user)
    return SocialPostOut.from_row(post)


@router.post("/social-posts/{post_id}/reconcile", response_model=SocialPostOut)
def reconcile_post(
    post_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SocialPostOut:
    post, principal = _post_scope(db, user, post_id, "editor")
    post = publishing.reconcile(db, post, principal.user)
    return SocialPostOut.from_row(post)


@router.post("/social-posts/{post_id}/resolve", response_model=SocialPostOut)
def resolve_outcome(
    post_id: str,
    payload: ResolveOutcomeIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SocialPostOut:
    post, principal = _post_scope(db, user, post_id, "editor")
    post = publishing.resolve_unknown(
        db,
        post,
        principal.user,
        published=payload.published,
        platform_post_id=payload.platform_post_id,
        post_url=payload.post_url,
    )
    return SocialPostOut.from_row(post)


_ = PublishPreviewOut

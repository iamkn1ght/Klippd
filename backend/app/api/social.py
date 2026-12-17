"""Social connections, OAuth start and callback."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import Principal, current_user, ensure_role, require_role, workspace_for
from ..errors import ApiError, not_found
from ..models import User
from ..schemas import AuthorizeOut, PlatformStatusOut, SocialConnectionOut
from ..services import analytics, social

router = APIRouter()


@router.get("/workspaces/{workspace_id}/social-platforms", response_model=list[PlatformStatusOut])
def list_platforms(principal: Principal = Depends(require_role("viewer"))) -> list[PlatformStatusOut]:
    return [PlatformStatusOut(**item) for item in social.list_platforms()]


@router.get("/workspaces/{workspace_id}/social-connections", response_model=list[SocialConnectionOut])
def list_connections(
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> list[SocialConnectionOut]:
    connections = social.list_connections(db, principal.workspace.id)
    return [social.connection_out(connection) for connection in connections]


@router.post(
    "/workspaces/{workspace_id}/social-connections/{platform_key}/authorize",
    response_model=AuthorizeOut,
)
def authorize_platform(
    platform_key: str,
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> AuthorizeOut:
    url = social.start_authorization(
        db,
        workspace_id=principal.workspace.id,
        user=principal.user,
        platform_key=platform_key,
    )
    return AuthorizeOut(authorization_url=url)


def _connection_scope(db: Session, user: User, connection_id: str, minimum: str = "viewer"):
    connection = db.get(social.SocialConnection, connection_id)
    if connection is None:
        raise not_found("Connection")
    principal = workspace_for(db, user, connection.workspace_id)
    ensure_role(principal, minimum)
    return connection, principal


@router.get("/social-connections/{platform_key}/callback", response_class=HTMLResponse)
def oauth_callback(
    platform_key: str,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """Provider redirect target.

    The signed ``state`` value binds this callback to the user who started it.
    """
    if not state:
        raise ApiError(400, "invalid_state", "The authorization response has no state value.")
    try:
        connection = social.complete_authorization(
            db,
            state_token=state,
            code=code,
            error=error or error_description,
        )
    except ApiError as exc:
        return HTMLResponse(
            status_code=exc.status_code,
            content=(
                "<html><body style='font-family:system-ui;padding:40px'>"
                f"<h2>Connection failed</h2><p>{exc.message}</p>"
                "<p>You can close this window and try again from Connected accounts.</p>"
                "</body></html>"
            ),
        )

    app_url = get_settings().app_base_url.rstrip("/")
    return HTMLResponse(
        content=(
            "<html><body style='font-family:system-ui;padding:40px'>"
            "<h2>Account connected</h2>"
            f"<p>{connection.platform_key} account "
            f"{(connection.account_handle or '')} is connected to Klippd.</p>"
            f"<p><a href='{app_url}/connected-accounts'>Return to Klippd</a></p>"
            "</body></html>"
        )
    )


@router.get("/social-connections/{connection_id}/status", response_model=SocialConnectionOut)
def connection_status(
    connection_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SocialConnectionOut:
    connection, _ = _connection_scope(db, user, connection_id)
    return social.connection_out(connection)


@router.post("/social-connections/{connection_id}/refresh", response_model=SocialConnectionOut)
def refresh_connection(
    connection_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SocialConnectionOut:
    connection, _ = _connection_scope(db, user, connection_id, "admin")
    social.refresh_connection(db, connection)
    return social.connection_out(connection)


@router.post("/social-connections/{connection_id}/sync")
def sync_connection(
    connection_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    connection, _ = _connection_scope(db, user, connection_id, "editor")
    count = analytics.enqueue_syncs_for_connection(db, connection, force=True)
    return {"enqueued": count}


@router.get("/social-connections/{connection_id}/analytics")
def connection_analytics(
    connection_id: str,
    start: str | None = None,
    end: str | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    from datetime import datetime

    connection, _ = _connection_scope(db, user, connection_id)
    start_dt = datetime.fromisoformat(start) if start else None
    end_dt = datetime.fromisoformat(end) if end else None
    result = analytics.account_analytics(db, connection, start=start_dt, end=end_dt)
    return result.model_dump(mode="json")


@router.delete("/social-connections/{connection_id}", response_model=SocialConnectionOut)
def disconnect(
    connection_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SocialConnectionOut:
    connection, principal = _connection_scope(db, user, connection_id, "admin")
    social.disconnect(db, connection, principal.user)
    return social.connection_out(connection)

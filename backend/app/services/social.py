"""Social account connections and OAuth handling."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..constants import (
    CONN_CONNECTED,
    CONN_DISCONNECTED,
    CONN_NEEDS_REAUTH,
    CONN_NOT_CONNECTED,
)
from ..db import utcnow
from ..errors import ApiError, bad_request, conflict, not_found
from ..models import OAuthState, SocialConnection, User
from ..providers.social import ProviderError, ProviderNotConfigured, get_provider, provider_statuses
from ..security import TokenCipher, create_token, decode_token
from ..schemas import SocialConnectionOut


def _cipher() -> TokenCipher:
    return TokenCipher(get_settings().secret_key)


def list_connections(db: Session, workspace_id: str) -> list[SocialConnection]:
    return list(
        db.scalars(
            select(SocialConnection)
            .where(SocialConnection.workspace_id == workspace_id)
            .order_by(SocialConnection.created_at.desc())
        )
    )


def get_connection(db: Session, workspace_id: str, connection_id: str) -> SocialConnection:
    connection = db.get(SocialConnection, connection_id)
    if connection is None or connection.workspace_id != workspace_id:
        raise not_found("Connection")
    return connection


def connection_out(connection: SocialConnection) -> SocialConnectionOut:
    provider = get_provider(connection.platform_key)
    return SocialConnectionOut(
        id=connection.id,
        platform_key=connection.platform_key,
        account_handle=connection.account_handle,
        account_display_name=connection.account_display_name,
        account_type=connection.account_type,
        connection_status=connection.connection_status,
        granted_scopes=[scope for scope in (connection.granted_scopes or "").split(" ") if scope],
        connected_at=connection.connected_at,
        last_successful_sync_at=connection.last_successful_sync_at,
        last_error_code=connection.last_error_code,
        last_error_message=connection.last_error_message,
        capabilities=provider.capabilities().to_dict(),
        token_expires_at=connection.token_expires_at,
    )


def list_platforms() -> list[dict[str, Any]]:
    return provider_statuses()


def _provider(platform_key: str):
    return get_provider(platform_key)


def start_authorization(db: Session, *, workspace_id: str, user: User, platform_key: str) -> str:
    provider = _provider(platform_key)
    if not provider.is_configured:
        raise ApiError(
            409,
            "provider_not_configured",
            provider.setup_message or f"{platform_key} is not configured.",
            {"docs": getattr(provider, "docs_url", None)},
        )

    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state_row = OAuthState(
        workspace_id=workspace_id,
        user_id=user.id,
        platform_key=platform_key,
        code_verifier=verifier,
        expires_at=utcnow() + timedelta(minutes=10),
    )
    db.add(state_row)
    db.commit()

    state_token = create_token(state_row.id, get_settings().secret_key, ttl_seconds=600, purpose="oauth")
    try:
        return provider.authorization_url(
            state=state_token,
            code_challenge=challenge,
            redirect_uri=get_settings().tiktok_redirect_uri,
        )
    except ProviderError as exc:
        raise ApiError(409, exc.code, exc.message) from exc


def complete_authorization(db: Session, *, state_token: str, code: str | None, error: str | None) -> SocialConnection:
    try:
        payload = decode_token(state_token, get_settings().secret_key, purpose="oauth")
    except ApiError:
        raise bad_request("invalid_state", "The authorization state is not valid or has expired.")
    state_row = db.get(OAuthState, payload.get("sub"))
    if state_row is None:
        raise bad_request("invalid_state", "The authorization state was not found.")
    if state_row.used_at is not None:
        raise bad_request("state_reused", "This authorization link was already used.")
    if state_row.expires_at.replace(tzinfo=None) < utcnow().replace(tzinfo=None):
        raise bad_request("state_expired", "The authorization link expired. Start again.")

    if error:
        state_row.used_at = utcnow()
        db.commit()
        raise bad_request("authorization_denied", f"The platform refused authorization: {error}")
    if not code:
        raise bad_request("missing_code", "The platform did not return an authorization code.")

    provider = _provider(state_row.platform_key)
    try:
        tokens, account = provider.exchange_code(
            code=code,
            code_verifier=state_row.code_verifier or "",
            redirect_uri=get_settings().tiktok_redirect_uri,
        )
    except ProviderNotConfigured as exc:
        raise ApiError(409, exc.code, exc.message) from exc
    except ProviderError as exc:
        raise ApiError(400, exc.code, exc.message) from exc

    state_row.used_at = utcnow()

    connection = db.scalar(
        select(SocialConnection).where(
            SocialConnection.workspace_id == state_row.workspace_id,
            SocialConnection.platform_key == state_row.platform_key,
            SocialConnection.provider_account_id == account.provider_account_id,
        )
    )
    cipher = _cipher()
    if connection is None:
        connection = SocialConnection(
            workspace_id=state_row.workspace_id,
            connected_by_user_id=state_row.user_id,
            platform_key=state_row.platform_key,
            provider_account_id=account.provider_account_id,
        )
        db.add(connection)

    connection.account_handle = account.handle
    connection.account_display_name = account.display_name
    connection.account_type = account.account_type
    connection.encrypted_access_token = cipher.encrypt(tokens.access_token)
    connection.encrypted_refresh_token = cipher.encrypt(tokens.refresh_token) if tokens.refresh_token else None
    connection.token_expires_at = tokens.expires_at
    connection.granted_scopes = " ".join(tokens.scopes)
    connection.connection_status = CONN_CONNECTED
    connection.connected_at = utcnow()
    connection.disconnected_at = None
    connection.last_error_code = None
    connection.last_error_message = None
    connection.provider_metadata_json = json.dumps({"raw": tokens.raw}, sort_keys=True, default=str)
    db.commit()

    from .. import audit

    audit.record(
        db,
        workspace_id=connection.workspace_id,
        actor_user_id=state_row.user_id,
        action="social.connection.created",
        resource_type="social_connection",
        resource_id=connection.id,
        metadata={"platform": connection.platform_key, "account": connection.account_handle},
    )
    db.commit()
    return connection


def access_token_for(db: Session, connection: SocialConnection) -> str:
    """Return a usable access token, refreshing it when it is close to expiry."""
    cipher = _cipher()
    if connection.connection_status == CONN_DISCONNECTED:
        raise conflict("connection_disconnected", "This account is disconnected. Connect it again.")
    if not connection.encrypted_access_token:
        raise conflict("connection_missing_token", "This account has no stored authorization. Reconnect it.")

    expires_at = connection.token_expires_at
    if expires_at is not None:
        naive_expiry = expires_at.replace(tzinfo=None)
        if naive_expiry <= utcnow().replace(tzinfo=None) + timedelta(seconds=60):
            return _refresh(db, connection)

    try:
        return cipher.decrypt(connection.encrypted_access_token)
    except ValueError:
        connection.connection_status = CONN_NEEDS_REAUTH
        db.commit()
        raise conflict("connection_needs_reauthorization", "Stored credentials are unreadable. Reconnect the account.")


def _refresh(db: Session, connection: SocialConnection) -> str:
    cipher = _cipher()
    provider = _provider(connection.platform_key)
    if not connection.encrypted_refresh_token:
        connection.connection_status = CONN_NEEDS_REAUTH
        db.commit()
        raise conflict("connection_needs_reauthorization", "This authorization expired. Reconnect the account.")
    try:
        refresh_token = cipher.decrypt(connection.encrypted_refresh_token)
        tokens = provider.refresh_tokens(refresh_token)
    except ProviderError as exc:
        connection.connection_status = CONN_NEEDS_REAUTH
        connection.last_error_code = exc.code
        connection.last_error_message = exc.message
        db.commit()
        raise conflict("connection_needs_reauthorization", exc.message) from exc

    connection.encrypted_access_token = cipher.encrypt(tokens.access_token)
    if tokens.refresh_token:
        connection.encrypted_refresh_token = cipher.encrypt(tokens.refresh_token)
    connection.token_expires_at = tokens.expires_at
    connection.connection_status = CONN_CONNECTED
    connection.last_error_code = None
    connection.last_error_message = None
    db.commit()
    return tokens.access_token


def refresh_connection(db: Session, connection: SocialConnection) -> SocialConnection:
    _refresh(db, connection)
    return connection


def disconnect(db: Session, connection: SocialConnection, actor: User) -> SocialConnection:
    token = None
    cipher = _cipher()
    if connection.encrypted_access_token:
        try:
            token = cipher.decrypt(connection.encrypted_access_token)
        except ValueError:
            token = None
    if token:
        try:
            _provider(connection.platform_key).revoke(access_token=token)
        except ProviderError:
            pass

    connection.encrypted_access_token = None
    connection.encrypted_refresh_token = None
    connection.connection_status = CONN_DISCONNECTED
    connection.disconnected_at = utcnow()
    db.commit()

    from .. import audit

    audit.record(
        db,
        workspace_id=connection.workspace_id,
        actor_user_id=actor.id,
        action="social.connection.disconnected",
        resource_type="social_connection",
        resource_id=connection.id,
        metadata={"platform": connection.platform_key},
    )
    db.commit()
    return connection


def mark_needs_reauth(connection: SocialConnection, code: str, message: str) -> None:
    connection.connection_status = CONN_NEEDS_REAUTH
    connection.last_error_code = code
    connection.last_error_message = message


def status_label(connection: SocialConnection) -> str:
    if connection.connection_status == CONN_NOT_CONNECTED:
        return CONN_NOT_CONNECTED
    return connection.connection_status

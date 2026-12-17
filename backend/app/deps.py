"""Authentication and workspace authorization dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .constants import ROLE_RANK
from .db import get_db
from .errors import forbidden, not_found, unauthorized
from .models import User, Workspace, WorkspaceMember
from .security import decode_token


@dataclass
class Principal:
    user: User
    workspace: Workspace
    role: str

    @property
    def is_admin(self) -> bool:
        return ROLE_RANK.get(self.role, 0) >= ROLE_RANK["admin"]


def _extract_bearer(authorization: str | None) -> str:
    if not authorization:
        raise unauthorized()
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise unauthorized("Use the header 'Authorization: Bearer <token>'.")
    return parts[1]


def current_user(
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None),
) -> User:
    token = _extract_bearer(authorization)
    payload = decode_token(token, get_settings().secret_key)
    user = db.get(User, payload.get("sub"))
    if user is None or user.deleted_at is not None:
        raise unauthorized("The account no longer exists.")
    return user


def current_staff(user: User = Depends(current_user)) -> User:
    """Staff-only dependency for the /admin operations area."""
    if not getattr(user, "is_staff", False):
        raise forbidden("This area is for staff only.")
    return user


def workspace_for(db: Session, user: User, workspace_id: str) -> Principal:
    workspace = db.get(Workspace, workspace_id)
    if workspace is None:
        raise not_found("Workspace")
    membership = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user.id,
        )
    )
    if membership is None:
        # Do not reveal that the workspace exists.
        raise not_found("Workspace")
    return Principal(user=user, workspace=workspace, role=membership.role)


def require_role(minimum: str) -> Callable[..., Principal]:
    """Dependency factory: workspace scoped access with a minimum role."""

    def dependency(workspace_id: str, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)) -> Principal:
        principal = workspace_for(db, user, workspace_id)
        if ROLE_RANK.get(principal.role, 0) < ROLE_RANK[minimum]:
            raise forbidden(f"This action needs the role '{minimum}' or higher.")
        request.state.principal = principal
        return principal

    return dependency


def ensure_role(principal: Principal, minimum: str) -> None:
    if ROLE_RANK.get(principal.role, 0) < ROLE_RANK[minimum]:
        raise forbidden(f"This action needs the role '{minimum}' or higher.")


def client_ip_hash(request: Request) -> str | None:
    import hashlib

    forwarded = request.headers.get("x-forwarded-for", "")
    address = (forwarded.split(",")[0].strip() or (request.client.host if request.client else "")).strip()
    if not address:
        return None
    return hashlib.sha256(address.encode()).hexdigest()[:32]

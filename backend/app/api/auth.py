"""Sign up, sign in, profile and workspaces."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..constants import ROLE_OWNER
from ..db import get_db, utcnow
from ..deps import Principal, current_user, require_role
from ..errors import bad_request, conflict, unauthorized
from ..models import User, Workspace, WorkspaceMember
from ..schemas import (
    MemberOut,
    ProfilePatchIn,
    SignInIn,
    SignUpIn,
    TokenOut,
    UserOut,
    WorkspaceCreateIn,
    WorkspaceOut,
)
from ..security import create_token, hash_password, verify_password

router = APIRouter()


def _issue_token(user: User) -> TokenOut:
    settings = get_settings()
    ttl = settings.access_token_ttl_minutes * 60
    token = create_token(user.id, settings.secret_key, ttl_seconds=ttl, purpose="access")
    return TokenOut(
        access_token=token,
        expires_in=ttl,
        user=UserOut.model_validate(user),
    )


def _create_workspace(db: Session, user: User, name: str) -> Workspace:
    workspace = Workspace(name=name, owner_user_id=user.id)
    db.add(workspace)
    db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=ROLE_OWNER))
    return workspace


def _age_on(birth: date, today: date) -> int:
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))


@router.post("/auth/signup", response_model=TokenOut, status_code=201)
def signup(payload: SignUpIn, db: Session = Depends(get_db)) -> TokenOut:
    email = payload.email.lower().strip()
    if db.scalar(select(User).where(User.email == email)) is not None:
        raise conflict("email_taken", "An account with this email already exists.")
    settings = get_settings()
    if payload.date_of_birth is not None:
        today = utcnow().date()
        if payload.date_of_birth > today:
            raise bad_request("bad_date_of_birth", "The date of birth is in the future.")
        if _age_on(payload.date_of_birth, today) < settings.min_age:
            raise bad_request(
                "under_minimum_age",
                f"You must be at least {settings.min_age} years old to use Klippd.",
            )
    display_name = (payload.display_name or email.split("@")[0]).strip()[:120] or "Creator"
    user = User(
        email=email,
        password_hash=hash_password(payload.password),
        display_name=display_name,
        account_type=payload.account_type,
        date_of_birth=payload.date_of_birth,
    )
    db.add(user)
    db.flush()
    _create_workspace(db, user, payload.workspace_name or f"{user.display_name}'s workspace")
    db.commit()
    return _issue_token(user)


@router.post("/auth/signin", response_model=TokenOut)
def signin(payload: SignInIn, db: Session = Depends(get_db)) -> TokenOut:
    email = payload.email.lower().strip()
    user = db.scalar(select(User).where(User.email == email))
    if user is None or user.deleted_at is not None or not verify_password(payload.password, user.password_hash):
        raise unauthorized("The email or password is not correct.")
    from ..db import utcnow

    user.last_login_at = utcnow()
    db.commit()
    return _issue_token(user)


@router.get("/auth/me", response_model=UserOut)
def me(user: User = Depends(current_user)) -> UserOut:
    return UserOut.model_validate(user)


@router.patch("/auth/me", response_model=UserOut)
def update_me(payload: ProfilePatchIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> UserOut:
    if payload.display_name is not None:
        user.display_name = payload.display_name.strip()
    if payload.timezone is not None:
        user.timezone = payload.timezone
    db.commit()
    return UserOut.model_validate(user)


@router.get("/workspaces")
def list_workspaces(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    memberships = list(db.scalars(select(WorkspaceMember).where(WorkspaceMember.user_id == user.id)))
    result = []
    for membership in memberships:
        workspace = db.get(Workspace, membership.workspace_id)
        if workspace is None:
            continue
        result.append(
            {
                "workspace": WorkspaceOut.model_validate(workspace).model_dump(),
                "role": membership.role,
            }
        )
    return result


@router.post("/workspaces", response_model=WorkspaceOut, status_code=201)
def create_workspace(
    payload: WorkspaceCreateIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> WorkspaceOut:
    workspace = _create_workspace(db, user, payload.name.strip())
    db.commit()
    return WorkspaceOut.model_validate(workspace)


@router.get("/workspaces/{workspace_id}", response_model=WorkspaceOut)
def get_workspace(principal: Principal = Depends(require_role("viewer"))) -> WorkspaceOut:
    return WorkspaceOut.model_validate(principal.workspace)


@router.get("/workspaces/{workspace_id}/members", response_model=list[MemberOut])
def list_members(
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> list[MemberOut]:
    rows = db.scalars(select(WorkspaceMember).where(WorkspaceMember.workspace_id == principal.workspace.id))
    return [MemberOut.model_validate(row) for row in rows]

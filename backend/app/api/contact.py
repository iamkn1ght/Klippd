"""Public contact, privacy and takedown request endpoints. No sign-in needed."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import client_ip_hash
from ..errors import bad_request
from ..models import User
from ..schemas import (
    ContactCreatedOut,
    ContactLookupIn,
    ContactRequestIn,
    ContactStatusOut,
)
from ..security import decode_token
from ..services import contact as contact_service

router = APIRouter()


def _optional_user(db: Session, authorization: str | None) -> User | None:
    if not authorization:
        return None
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    try:
        payload = decode_token(parts[1], get_settings().secret_key)
    except Exception:
        return None
    user = db.get(User, payload.get("sub"))
    if user is None or user.deleted_at is not None:
        return None
    return user


@router.get("/contact/config")
def contact_config() -> dict:
    settings = get_settings()
    return {
        "turnstile_enabled": bool(settings.contact_turnstile_enabled),
        "turnstile_site_key": settings.contact_turnstile_site_key if settings.contact_turnstile_enabled else "",
        "rates": {
            "takedown": "Staff review the notice and can suspend the clip or project at once.",
            "privacy": "Signed-in users can export or delete data in Settings now.",
            "general": "Staff read the message and reply through the given contact.",
        },
    }


@router.post("/contact/requests", response_model=ContactCreatedOut, status_code=201)
def submit_contact_request(
    payload: ContactRequestIn,
    request: Request,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> ContactCreatedOut:
    remote_ip = request.client.host if request.client else None
    user = _optional_user(db, authorization)
    _, data = contact_service.create_request(
        db, payload, remote_ip=remote_ip, signed_in_user=user
    )
    return ContactCreatedOut(**data)


@router.post("/contact/requests/lookup", response_model=ContactStatusOut)
def lookup_contact_status(
    payload: ContactLookupIn,
    db: Session = Depends(get_db),
) -> ContactStatusOut:
    data = contact_service.lookup_status(db, payload.reference, payload.reply_contact)
    return ContactStatusOut(**data)


_ = (bad_request, client_ip_hash)

"""Public contact requests, staff handling and content suspension."""

from __future__ import annotations

import json
import logging
import re
import secrets
from typing import Any

import httpx
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..db import utcnow
from ..errors import ApiError, bad_request, not_found
from ..models import (
    Asset,
    AuditLog,
    Clip,
    ContactRequest,
    ContactRequestEvent,
    Project,
    User,
)

logger = logging.getLogger("klippd.contact")

TYPES = ("takedown", "privacy", "general")
STATUSES = ("new", "in_review", "actioned", "rejected", "closed")
REFERENCE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
PHONE_CHARS = re.compile(r"[^0-9+]")


def normalize_contact(value: str) -> str:
    """Compare reply contacts without storing a second public form."""
    cleaned = (value or "").strip()
    if "@" in cleaned:
        return cleaned.lower()
    return "".join(ch for ch in cleaned if ch.isdigit())


def _new_reference(db: Session) -> str:
    day = utcnow().strftime("%Y%m%d")
    for _ in range(10):
        suffix = "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(8))
        reference = f"KL-{day}-{suffix}"
        exists = db.scalar(select(ContactRequest.id).where(ContactRequest.reference == reference))
        if exists is None:
            return reference
    raise RuntimeError("Could not allocate a contact reference.")


def verify_turnstile(token: str | None, remote_ip: str | None) -> None:
    settings = get_settings()
    if not settings.contact_turnstile_enabled:
        return
    if not token:
        raise bad_request("captcha_required", "Complete the anti-spam check and try again.")
    if not settings.contact_turnstile_secret_key:
        raise bad_request("captcha_not_configured", "The anti-spam check is not configured.")
    try:
        response = httpx.post(
            "https://challenges.cloudflare.com/turnstile/v0/siteverify",
            data={
                "secret": settings.contact_turnstile_secret_key,
                "response": token,
                **({"remoteip": remote_ip} if remote_ip else {}),
            },
            timeout=5.0,
        )
        ok = response.status_code == 200 and bool(response.json().get("success"))
    except Exception:
        logger.warning("Turnstile check could not be reached.")
        ok = False
    if not ok:
        raise bad_request("captcha_failed", "The anti-spam check failed. Try again.")


def notify_discord(reference: str, request_type: str, created_at) -> None:
    """Send only the reference, type and time. Never names, contacts or text."""
    settings = get_settings()
    url = settings.contact_discord_webhook_url.strip()
    if not url:
        return
    content = f"New contact request | reference: {reference} | type: {request_type} | time: {created_at.isoformat()}"
    try:
        response = httpx.post(url, json={"content": content}, timeout=3.0)
        if getattr(response, "status_code", 200) >= 400:
            logger.warning("Contact webhook returned HTTP %s.", response.status_code)
    except Exception:
        logger.warning("Contact webhook could not be reached.")


def _next_steps(request_type: str) -> list[str]:
    if request_type == "takedown":
        return [
            "Keep your reference number and reply contact. You need both to check the status.",
            "Staff review the notice and may ask you for missing details through your reply contact.",
            "If the notice is valid, staff can suspend the clip or project at once while review continues.",
            "The status and resolution note appear on the contact page when the review ends.",
        ]
    if request_type == "privacy":
        return [
            "Keep your reference number and reply contact. You need both to check the status.",
            "If you are signed in, use Settings to export or delete your account data now.",
            "Staff review privacy requests and reply through your chosen contact.",
            "The status and resolution note appear on the contact page when the request closes.",
        ]
    return [
        "Keep your reference number and reply contact. You need both to check the status.",
        "Staff read the message and reply through your chosen contact.",
        "You can check the status and resolution note on the contact page at any time.",
    ]


def create_request(
    db: Session,
    payload,
    *,
    remote_ip: str | None = None,
    signed_in_user: User | None = None,
) -> tuple[ContactRequest, dict[str, Any]]:
    # Honeypot: a filled hidden field is spam. Do not keep the row.
    if (getattr(payload, "website", "") or "").strip():
        raise bad_request("spam_rejected", "The request could not be submitted.")
    verify_turnstile(getattr(payload, "turnstile_token", None), remote_ip)
    reference = _new_reference(db)
    row = ContactRequest(
        reference=reference,
        request_type=payload.type,
        status="new",
        name=payload.name.strip(),
        reply_contact=payload.reply_contact.strip(),
        description=payload.description.strip(),
        content_ref=(payload.content_link_or_clip_id or "").strip() or None,
        content_relationship=(payload.relationship or "").strip() or None,
        good_faith=bool(payload.good_faith),
        signature=(payload.signature or "").strip() or None,
    )
    db.add(row)
    db.flush()
    db.add(
        ContactRequestEvent(
            request_id=row.id,
            actor_user_id=None,
            action="contact.request_created",
            details_json=json.dumps({"type": row.request_type}),
        )
    )
    db.commit()
    notify_discord(row.reference, row.request_type, row.created_at)
    privacy_url = None
    if row.request_type == "privacy" and signed_in_user is not None:
        privacy_url = "/#/settings"
    return row, {
        "reference": row.reference,
        "type": row.request_type,
        "status": row.status,
        "next_steps": _next_steps(row.request_type),
        "privacy_tools_url": privacy_url,
    }


def lookup_status(db: Session, reference: str, reply_contact: str) -> dict[str, Any]:
    needle = (reference or "").strip().upper()
    row = db.scalar(select(ContactRequest).where(ContactRequest.reference == needle))
    if row is None or normalize_contact(row.reply_contact) != normalize_contact(reply_contact):
        raise not_found("Contact request")
    return {"status": row.status, "resolution_note": row.resolution_note}


def _serialize_event(event: ContactRequestEvent, actor_names: dict[str, str]) -> dict[str, Any]:
    try:
        details = json.loads(event.details_json or "{}")
    except json.JSONDecodeError:
        details = {}
    return {
        "id": event.id,
        "action": event.action,
        "actor_user_id": event.actor_user_id,
        "actor_name": actor_names.get(event.actor_user_id or ""),
        "details": details,
        "created_at": event.created_at,
    }


def serialize_admin_request(db: Session, row: ContactRequest) -> dict[str, Any]:
    handled_name = None
    if row.handled_by:
        handler = db.get(User, row.handled_by)
        handled_name = handler.display_name if handler else None
    events = list(
        db.scalars(
            select(ContactRequestEvent)
            .where(ContactRequestEvent.request_id == row.id)
            .order_by(ContactRequestEvent.created_at)
        )
    )
    actor_ids = {event.actor_user_id for event in events if event.actor_user_id}
    actor_names: dict[str, str] = {}
    if actor_ids:
        for user in db.scalars(select(User).where(User.id.in_(actor_ids))):
            actor_names[user.id] = user.display_name
    return {
        "id": row.id,
        "reference": row.reference,
        "type": row.request_type,
        "status": row.status,
        "name": row.name,
        "reply_contact": row.reply_contact,
        "description": row.description,
        "content_link_or_clip_id": row.content_ref,
        "relationship": row.content_relationship,
        "good_faith": row.good_faith,
        "signature": row.signature,
        "handled_by": row.handled_by,
        "handled_by_name": handled_name,
        "staff_notes": row.staff_notes,
        "resolution_note": row.resolution_note,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "events": [_serialize_event(event, actor_names) for event in events],
    }


def list_requests(
    db: Session,
    *,
    type_filter: str | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = 100,
) -> list[ContactRequest]:
    statement = select(ContactRequest)
    if type_filter:
        statement = statement.where(ContactRequest.request_type == type_filter)
    if status:
        statement = statement.where(ContactRequest.status == status)
    if q:
        needle = f"%{q.strip().lower()}%"
        statement = statement.where(
            or_(
                func.lower(ContactRequest.reference).like(needle),
                func.lower(ContactRequest.name).like(needle),
                func.lower(ContactRequest.reply_contact).like(needle),
                func.lower(ContactRequest.description).like(needle),
            )
        )
    return list(
        db.scalars(
            statement.order_by(ContactRequest.created_at.desc()).limit(max(1, min(limit, 200)))
        )
    )


def _record_event(
    db: Session, request: ContactRequest, staff: User, action: str, details: dict[str, Any]
) -> None:
    db.add(
        ContactRequestEvent(
            request_id=request.id,
            actor_user_id=staff.id,
            action=action,
            details_json=json.dumps(details, sort_keys=True),
        )
    )


def update_request(db: Session, request: ContactRequest, staff: User, payload) -> ContactRequest:
    changed = False
    if payload.status is not None and payload.status != request.status:
        old = request.status
        request.status = payload.status
        request.handled_by = staff.id
        _record_event(db, request, staff, "contact.status_changed", {"from": old, "to": payload.status})
        changed = True
    if "staff_notes" in payload.model_fields_set:
        new_value = (payload.staff_notes or "").strip() or None
        if new_value != request.staff_notes:
            request.staff_notes = new_value
            request.handled_by = staff.id
            _record_event(db, request, staff, "contact.staff_notes_updated", {"staff_notes": new_value})
            changed = True
    if "resolution_note" in payload.model_fields_set:
        new_value = (payload.resolution_note or "").strip() or None
        if new_value != request.resolution_note:
            request.resolution_note = new_value
            request.handled_by = staff.id
            _record_event(db, request, staff, "contact.resolution_note_updated", {"resolution_note": new_value})
            changed = True
    if not changed:
        return request
    request.updated_at = utcnow()
    db.commit()
    return request


def _target(db: Session, target_type: str, target_id: str) -> tuple[Clip | Project, str]:
    if target_type == "clip":
        clip = db.get(Clip, target_id)
        if clip is None:
            raise not_found("Clip")
        return clip, clip.workspace_id
    project = db.get(Project, target_id)
    if project is None:
        raise not_found("Project")
    return project, project.workspace_id


def suspend_target(
    db: Session, request: ContactRequest, staff: User, target_type: str, target_id: str, reason: str
) -> dict[str, Any]:
    target, workspace_id = _target(db, target_type, target_id)
    now = utcnow()
    target.suspended_at = now
    target.suspension_reason = reason
    title = getattr(target, "title", None)
    if request.status == "new":
        _record_event(db, request, staff, "contact.status_changed", {"from": "new", "to": "in_review"})
        request.status = "in_review"
    request.handled_by = staff.id
    request.updated_at = now
    _record_event(
        db,
        request,
        staff,
        f"contact.{target_type}_suspended",
        {"target_type": target_type, "target_id": target_id, "reason": reason, "title": title},
    )
    audit.record(
        db,
        workspace_id=workspace_id,
        actor_user_id=staff.id,
        action=f"contact.suspended_{target_type}",
        resource_type=target_type,
        resource_id=target_id,
        metadata={"reason": reason, "contact_request_id": request.id, "reference": request.reference},
    )
    db.commit()
    return {
        "target_type": target_type,
        "target_id": target_id,
        "suspended": True,
        "suspended_at": now,
        "reason": reason,
    }


def reverse_suspension(
    db: Session, request: ContactRequest, staff: User, target_type: str, target_id: str, reason: str | None
) -> dict[str, Any]:
    target, workspace_id = _target(db, target_type, target_id)
    if target.suspended_at is None:
        raise bad_request("not_suspended", "This content is not suspended.")
    old_reason = target.suspension_reason
    target.suspended_at = None
    target.suspension_reason = None
    now = utcnow()
    request.handled_by = staff.id
    request.updated_at = now
    _record_event(
        db,
        request,
        staff,
        f"contact.{target_type}_suspension_reversed",
        {"target_type": target_type, "target_id": target_id, "reason": reason, "previous_reason": old_reason},
    )
    audit.record(
        db,
        workspace_id=workspace_id,
        actor_user_id=staff.id,
        action=f"contact.reversed_{target_type}_suspension",
        resource_type=target_type,
        resource_id=target_id,
        metadata={
            "reason": reason,
            "previous_reason": old_reason,
            "contact_request_id": request.id,
            "reference": request.reference,
        },
    )
    db.commit()
    return {
        "target_type": target_type,
        "target_id": target_id,
        "suspended": False,
        "suspended_at": None,
        "reason": reason,
    }


def suspension_error(reason: str) -> ApiError:
    return ApiError(
        423,
        "content_suspended",
        "This content is suspended during a rights or safety review. Contact staff for a review.",
        {"reason": reason},
    )


def clip_suspension_reason(db: Session, clip: Clip) -> str | None:
    if clip.suspended_at is not None:
        return clip.suspension_reason or "Suspended by staff."
    project = db.get(Project, clip.project_id)
    if project is not None and project.suspended_at is not None:
        return project.suspension_reason or "The project is suspended by staff."
    return None


def project_suspension_reason(project: Project) -> str | None:
    if project.suspended_at is not None:
        return project.suspension_reason or "The project is suspended by staff."
    return None


def asset_suspension_reason(db: Session, asset: Asset) -> str | None:
    if asset.project_id:
        project = db.get(Project, asset.project_id)
        if project is not None and project.suspended_at is not None:
            return project.suspension_reason or "The project is suspended by staff."
    clips = list(db.scalars(select(Clip).where(Clip.rendered_asset_id == asset.id)))
    for clip in clips:
        reason = clip_suspension_reason(db, clip)
        if reason:
            return reason
    return None


def ensure_asset_downloadable(db: Session, asset: Asset) -> None:
    reason = asset_suspension_reason(db, asset)
    if reason:
        raise suspension_error(reason)


def staff_media_access(db: Session, staff: User, asset_id: str, reason: str) -> dict[str, Any]:
    asset = db.get(Asset, asset_id)
    if asset is None or asset.deleted_at is not None:
        raise not_found("Asset")
    ensure_asset_downloadable(db, asset)
    from .assets import sign_download

    url, expires_at = sign_download(asset)
    audit.record(
        db,
        workspace_id=asset.workspace_id,
        actor_user_id=staff.id,
        action="staff.media_accessed",
        resource_type="asset",
        resource_id=asset.id,
        metadata={"reason": reason, "filename": asset.original_filename},
    )
    db.commit()
    return {"asset_id": asset.id, "url": url, "expires_at": expires_at, "reason": reason}


def list_staff_media_access(db: Session, limit: int = 25) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(
            select(AuditLog)
            .where(AuditLog.action == "staff.media_accessed")
            .order_by(AuditLog.created_at.desc())
            .limit(max(1, min(limit, 100)))
        )
    )
    actor_ids = {row.actor_user_id for row in rows if row.actor_user_id}
    names: dict[str, str] = {}
    if actor_ids:
        for user in db.scalars(select(User).where(User.id.in_(actor_ids))):
            names[user.id] = user.display_name
    result = []
    for row in rows:
        try:
            metadata = json.loads(row.metadata_json or "{}")
        except json.JSONDecodeError:
            metadata = {}
        result.append(
            {
                "id": row.id,
                "actor_user_id": row.actor_user_id,
                "actor_name": names.get(row.actor_user_id or ""),
                "asset_id": row.resource_id,
                "workspace_id": row.workspace_id,
                "reason": metadata.get("reason"),
                "created_at": row.created_at,
            }
        )
    return result

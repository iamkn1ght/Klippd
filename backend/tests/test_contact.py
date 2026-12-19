"""Contact, privacy and takedown requests: validation, abuse guards, admin, suspension."""

from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal, utcnow
from app.models import (
    Asset,
    AuditLog,
    Clip,
    ContactRequest,
    ContactRequestEvent,
    Project,
    SocialConnection,
    User,
)
from app.ratelimit import limiter
from app.storage import get_storage


def make_staff(account: dict) -> None:
    db = SessionLocal()
    try:
        user = db.get(User, account["user"]["id"])
        user.is_staff = True
        db.commit()
    finally:
        db.close()


def general_payload(**overrides) -> dict:
    payload = {
        "type": "general",
        "name": "Test User",
        "reply_contact": "person@example.test",
        "description": "This is a general question about the private beta.",
    }
    payload.update(overrides)
    return payload


def takedown_payload(**overrides) -> dict:
    payload = {
        "type": "takedown",
        "name": "Rights Owner",
        "reply_contact": "+254 700 123 456",
        "description": "This clip uses my video without permission.",
        "content_link_or_clip_id": "clip-123",
        "relationship": "I am the owner of the original video.",
        "good_faith": True,
        "signature": "Rights Owner",
    }
    payload.update(overrides)
    return payload


def test_contact_validation_and_honeypot_spam(client):
    missing = takedown_payload()
    missing.pop("signature")
    missing.pop("relationship")
    missing.pop("good_faith")
    missing.pop("content_link_or_clip_id")
    response = client.post("/api/v1/contact/requests", json=missing)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"

    bad_contact = client.post(
        "/api/v1/contact/requests", json=general_payload(reply_contact="not-an-email-or-phone")
    )
    assert bad_contact.status_code == 422

    too_long = client.post(
        "/api/v1/contact/requests", json=general_payload(name="x" * 121)
    )
    assert too_long.status_code == 422

    spam = client.post(
        "/api/v1/contact/requests", json=general_payload(website="https://spam.example")
    )
    assert spam.status_code == 400
    assert spam.json()["error"]["code"] == "spam_rejected"

    db = SessionLocal()
    try:
        assert db.query(ContactRequest).count() == 0
    finally:
        db.close()


def test_contact_rate_limit_per_client_address(client):
    settings = get_settings()
    old_enabled = settings.rate_limit_enabled
    old_requests = settings.rate_limit_contact_requests
    old_window = settings.rate_limit_contact_window_seconds
    settings.rate_limit_enabled = True
    settings.rate_limit_contact_requests = 2
    settings.rate_limit_contact_window_seconds = 3600
    limiter.reset()
    try:
        first = client.post("/api/v1/contact/requests", json=general_payload())
        second = client.post("/api/v1/contact/requests", json=general_payload())
        third = client.post("/api/v1/contact/requests", json=general_payload())
        assert first.status_code == 201, first.text
        assert second.status_code == 201, second.text
        assert third.status_code == 429
        assert third.json()["error"]["code"] == "rate_limited"
        assert third.headers["Retry-After"]
    finally:
        settings.rate_limit_enabled = old_enabled
        settings.rate_limit_contact_requests = old_requests
        settings.rate_limit_contact_window_seconds = old_window
        limiter.reset()


def test_contact_reference_next_steps_and_status_lookup(client, account):
    made = client.post("/api/v1/contact/requests", json=takedown_payload())
    assert made.status_code == 201, made.text
    body = made.json()
    assert body["reference"].startswith("KL-")
    assert body["type"] == "takedown"
    assert body["status"] == "new"
    assert body["next_steps"]
    assert body["privacy_tools_url"] is None

    reference = body["reference"]
    wrong = client.post(
        "/api/v1/contact/requests/lookup",
        json={"reference": reference, "reply_contact": "other@example.test"},
    )
    assert wrong.status_code == 404
    unknown = client.post(
        "/api/v1/contact/requests/lookup",
        json={"reference": "KL-00000000-NOPE", "reply_contact": "+254700123456"},
    )
    assert unknown.status_code == 404

    lookup = client.post(
        "/api/v1/contact/requests/lookup",
        json={"reference": reference.lower(), "reply_contact": "254700123456"},
    )
    assert lookup.status_code == 200, lookup.text
    assert set(lookup.json().keys()) == {"status", "resolution_note"}
    assert lookup.json()["status"] == "new"
    assert lookup.json()["resolution_note"] is None

    make_staff(account)
    rows = client.get("/api/v1/admin/contact-requests", headers=account["headers"]).json()
    assert len(rows) == 1
    request_id = rows[0]["id"]
    patched = client.patch(
        f"/api/v1/admin/contact-requests/{request_id}",
        json={"status": "actioned", "resolution_note": "The clip was removed."},
        headers=account["headers"],
    )
    assert patched.status_code == 200, patched.text
    updated = client.post(
        "/api/v1/contact/requests/lookup",
        json={"reference": reference, "reply_contact": "+254 700 123 456"},
    ).json()
    assert updated == {"status": "actioned", "resolution_note": "The clip was removed."}


def test_privacy_request_from_signed_in_user_links_tools(client, account):
    signed = client.post(
        "/api/v1/contact/requests",
        json=general_payload(type="privacy", description="Please export or delete my data."),
        headers=account["headers"],
    )
    assert signed.status_code == 201, signed.text
    assert signed.json()["privacy_tools_url"] == "/#/settings"
    anonymous = client.post(
        "/api/v1/contact/requests",
        json=general_payload(type="privacy", description="Please delete my old account data."),
    )
    assert anonymous.status_code == 201
    assert anonymous.json()["privacy_tools_url"] is None


def test_discord_webhook_gets_only_reference_type_and_time(client, monkeypatch):
    captured = {}

    class FakeResponse:
        status_code = 204

    def fake_post(url, json=None, timeout=None, **kwargs):
        captured["url"] = url
        captured["json"] = json
        captured["timeout"] = timeout
        return FakeResponse()

    settings = get_settings()
    old = settings.contact_discord_webhook_url
    settings.contact_discord_webhook_url = "https://discord.com/api/webhooks/test/token"
    monkeypatch.setattr("app.services.contact.httpx.post", fake_post)
    try:
        response = client.post(
            "/api/v1/contact/requests",
            json=general_payload(
                name="Secret Name",
                reply_contact="private@example.test",
                description="Confidential description text",
            ),
        )
    finally:
        settings.contact_discord_webhook_url = old
    assert response.status_code == 201, response.text
    assert list(captured["json"].keys()) == ["content"]
    content = captured["json"]["content"]
    assert response.json()["reference"] in content
    assert "general" in content
    assert "Secret Name" not in content
    assert "private@example.test" not in content
    assert "Confidential" not in content


def test_turnstile_is_optional_and_verifies_when_enabled(client, monkeypatch):
    settings = get_settings()
    old_enabled = settings.contact_turnstile_enabled
    old_secret = settings.contact_turnstile_secret_key
    old_post = __import__("app.services.contact", fromlist=["httpx"]).httpx.post
    settings.contact_turnstile_enabled = True
    settings.contact_turnstile_secret_key = "test-secret"
    try:
        missing = client.post("/api/v1/contact/requests", json=general_payload())
        assert missing.status_code == 400
        assert missing.json()["error"]["code"] == "captcha_required"

        class FakeResponse:
            status_code = 200

            def json(self):
                return {"success": True}

        def fake_post(url, data=None, timeout=None, **kwargs):
            assert "challenges.cloudflare.com" in url
            assert data["secret"] == "test-secret"
            assert data["response"] == "good-token"
            return FakeResponse()

        monkeypatch.setattr("app.services.contact.httpx.post", fake_post)
        accepted = client.post(
            "/api/v1/contact/requests",
            json=general_payload(turnstile_token="good-token"),
        )
        assert accepted.status_code == 201, accepted.text
    finally:
        settings.contact_turnstile_enabled = old_enabled
        settings.contact_turnstile_secret_key = old_secret
        monkeypatch.setattr("app.services.contact.httpx.post", old_post)


def _project_with_rendered_clip(account: dict) -> tuple[str, str, str]:
    db = SessionLocal()
    try:
        project = Project(
            workspace_id=account["workspace_id"],
            created_by=account["user"]["id"],
            title="Suspended project",
            status="ready_for_review",
            settings_json="{}",
        )
        db.add(project)
        db.flush()
        asset = Asset(
            workspace_id=account["workspace_id"],
            project_id=project.id,
            asset_type="rendered_clip",
            storage_key=f"workspaces/{account['workspace_id']}/projects/{project.id}/render/clip.mp4",
            original_filename="clip.mp4",
            mime_type="video/mp4",
            processing_status="ready",
        )
        db.add(asset)
        db.flush()
        get_storage().save_bytes(asset.storage_key, b"fake-video-bytes" * 100)
        clip = Clip(
            workspace_id=account["workspace_id"],
            project_id=project.id,
            rendered_asset_id=asset.id,
            title="A clip to suspend",
            start_ms=0,
            end_ms=10_000,
            duration_ms=10_000,
            aspect_ratio="9:16",
            status="approved",
            current_version_id=str(uuid4()),
            approved_by=account["user"]["id"],
            approved_at=utcnow(),
            approved_version_id=None,
        )
        clip.approved_version_id = clip.current_version_id
        db.add(clip)
        db.flush()
        connection = SocialConnection(
            workspace_id=account["workspace_id"],
            connected_by_user_id=account["user"]["id"],
            platform_key="tiktok",
            provider_account_id="acc-suspend",
            account_handle="@suspend",
            connection_status="connected",
            encrypted_access_token="token",
            granted_scopes="video.publish",
            provider_metadata_json="{}",
        )
        db.add(connection)
        db.commit()
        return project.id, clip.id, asset.id
    finally:
        db.close()


def test_takedown_suspend_blocks_download_and_publish_then_reverses(
    client, account, fake_provider
):
    make_staff(account)
    project_id, clip_id, asset_id = _project_with_rendered_clip(account)
    headers = account["headers"]
    before = client.get(f"/api/v1/assets/{asset_id}/download-url", headers=headers)
    assert before.status_code == 200, before.text
    signed_path = before.json()["url"].split("http://testserver")[-1]

    made = client.post("/api/v1/contact/requests", json=takedown_payload(content_link_or_clip_id=clip_id))
    assert made.status_code == 201, made.text
    request_id = client.get("/api/v1/admin/contact-requests", headers=headers).json()[0]["id"]

    # Reason is required.
    no_reason = client.post(
        f"/api/v1/admin/contact-requests/{request_id}/suspend",
        json={"target_type": "clip", "target_id": clip_id, "reason": ""},
        headers=headers,
    )
    assert no_reason.status_code == 422

    suspended = client.post(
        f"/api/v1/admin/contact-requests/{request_id}/suspend",
        json={"target_type": "clip", "target_id": clip_id, "reason": "Valid takedown notice"},
        headers=headers,
    )
    assert suspended.status_code == 200, suspended.text
    assert suspended.json()["suspended"] is True
    assert suspended.json()["reason"] == "Valid takedown notice"

    listed = client.get(f"/api/v1/clips/{clip_id}", headers=headers).json()
    assert listed["suspended_at"] is not None
    assert listed["suspension_reason"] == "Valid takedown notice"

    download = client.get(f"/api/v1/assets/{asset_id}/download-url", headers=headers)
    assert download.status_code == 423
    assert download.json()["error"]["code"] == "content_suspended"
    content = client.get(signed_path)
    assert content.status_code == 423

    db = SessionLocal()
    try:
        connection = db.scalar(
            select(SocialConnection).where(SocialConnection.workspace_id == account["workspace_id"])
        )
        connection_id = connection.id
    finally:
        db.close()
    preview = client.post(
        f"/api/v1/clips/{clip_id}/publish-previews",
        json={"connection_id": connection_id, "post_text": "Should be blocked"},
        headers=headers,
    )
    assert preview.status_code == 423
    confirm = client.post(
        f"/api/v1/clips/{clip_id}/publish-confirmations",
        json={"connection_id": connection_id, "post_text": "Should be blocked", "confirm": True},
        headers=headers,
    )
    assert confirm.status_code == 423
    assert fake_provider.published == []

    detail = client.get(f"/api/v1/admin/contact-requests/{request_id}", headers=headers).json()
    assert detail["status"] == "in_review"
    actions = [event["action"] for event in detail["events"]]
    assert "contact.clip_suspended" in actions
    assert "contact.status_changed" in actions
    assert any(event["details"].get("reason") == "Valid takedown notice" for event in detail["events"])

    db = SessionLocal()
    try:
        entry = db.scalar(
            select(AuditLog).where(
                AuditLog.action == "contact.suspended_clip",
                AuditLog.resource_id == clip_id,
            )
        )
        assert entry is not None
        metadata = json.loads(entry.metadata_json)
        assert metadata["reason"] == "Valid takedown notice"
        assert metadata["reference"] == made.json()["reference"]
    finally:
        db.close()

    reversed_response = client.post(
        f"/api/v1/admin/contact-requests/{request_id}/reverse-suspension",
        json={"target_type": "clip", "target_id": clip_id, "reason": "Counter-notice accepted"},
        headers=headers,
    )
    assert reversed_response.status_code == 200, reversed_response.text
    assert reversed_response.json()["suspended"] is False
    after = client.get(f"/api/v1/assets/{asset_id}/download-url", headers=headers)
    assert after.status_code == 200, after.text
    again = client.post(
        f"/api/v1/admin/contact-requests/{request_id}/reverse-suspension",
        json={"target_type": "clip", "target_id": clip_id},
        headers=headers,
    )
    assert again.status_code == 400

    detail = client.get(f"/api/v1/admin/contact-requests/{request_id}", headers=headers).json()
    assert "contact.clip_suspension_reversed" in [event["action"] for event in detail["events"]]


def test_project_suspension_blocks_its_clip_and_export(client, account):
    make_staff(account)
    project_id, clip_id, asset_id = _project_with_rendered_clip(account)
    headers = account["headers"]
    made = client.post(
        "/api/v1/contact/requests", json=takedown_payload(content_link_or_clip_id=project_id)
    )
    request_id = client.get("/api/v1/admin/contact-requests", headers=headers).json()[0]["id"]
    response = client.post(
        f"/api/v1/admin/contact-requests/{request_id}/suspend",
        json={"target_type": "project", "target_id": project_id, "reason": "Rights review"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    blocked = client.get(f"/api/v1/assets/{asset_id}/download-url", headers=headers)
    assert blocked.status_code == 423
    pack = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/projects/{project_id}/export-pack",
        headers=headers,
    )
    assert pack.status_code == 423
    project = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/projects/{project_id}", headers=headers
    ).json()
    assert project["suspension_reason"] == "Rights review"


def test_admin_contact_inbox_access_filters_and_every_change_audited(client, account):
    assert client.get("/api/v1/admin/contact-requests", headers=account["headers"]).status_code == 403
    make_staff(account)
    headers = account["headers"]
    first = client.post("/api/v1/contact/requests", json=general_payload()).json()
    second = client.post("/api/v1/contact/requests", json=takedown_payload()).json()

    general_rows = client.get(
        "/api/v1/admin/contact-requests", params={"type": "general"}, headers=headers
    ).json()
    assert [row["reference"] for row in general_rows] == [first["reference"]]
    new_rows = client.get(
        "/api/v1/admin/contact-requests", params={"status": "new", "q": "Rights"}, headers=headers
    ).json()
    assert [row["reference"] for row in new_rows] == [second["reference"]]

    request_id = general_rows[0]["id"]
    first_patch = client.patch(
        f"/api/v1/admin/contact-requests/{request_id}",
        json={"status": "in_review", "staff_notes": "Checking account logs."},
        headers=headers,
    )
    assert first_patch.status_code == 200, first_patch.text
    second_patch = client.patch(
        f"/api/v1/admin/contact-requests/{request_id}",
        json={"resolution_note": "Answered through the reply contact.", "status": "closed"},
        headers=headers,
    )
    assert second_patch.status_code == 200, second_patch.text
    detail = client.get(f"/api/v1/admin/contact-requests/{request_id}", headers=headers).json()
    assert detail["staff_notes"] == "Checking account logs."
    assert detail["resolution_note"] == "Answered through the reply contact."
    assert detail["handled_by"] == account["user"]["id"]
    assert detail["handled_by_name"] == account["user"]["display_name"]
    actions = [event["action"] for event in detail["events"]]
    assert "contact.status_changed" in actions
    assert "contact.staff_notes_updated" in actions
    assert "contact.resolution_note_updated" in actions


def test_contact_retention_default_and_off(client):
    from app.services.privacy import apply_retention

    made = client.post("/api/v1/contact/requests", json=general_payload()).json()
    db = SessionLocal()
    try:
        row = db.scalar(select(ContactRequest).where(ContactRequest.reference == made["reference"]))
        row.created_at = utcnow() - timedelta(days=400)
        db.commit()
        request_id = row.id
        settings = get_settings()
        old_days = settings.contact_retention_days
        settings.contact_retention_days = 0
        try:
            off = apply_retention(db, dry_run=False)
        finally:
            settings.contact_retention_days = old_days
        assert off["deleted"].get("contact_requests", 0) == 0
        assert off["contact_retention_days"] == 0
        assert db.get(ContactRequest, request_id) is not None

        report = apply_retention(db, dry_run=True)
        assert report["deleted"]["contact_requests"] == 1
        assert db.get(ContactRequest, request_id) is not None
        applied = apply_retention(db, dry_run=False)
        assert applied["deleted"]["contact_requests"] == 1
        assert db.get(ContactRequest, request_id) is None
        assert db.query(ContactRequestEvent).filter_by(request_id=request_id).count() == 0
        assert applied["contact_retention_days"] == 365
    finally:
        db.close()

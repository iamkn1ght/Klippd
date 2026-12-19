"""Staff area: access control, global status, job retry, user lookup."""

from __future__ import annotations

from app.db import SessionLocal
from app.jobs import enqueue, mark_failed
from app.models import Asset, User
from app.storage import get_storage


def make_staff(account: dict) -> None:
    db = SessionLocal()
    try:
        user = db.get(User, account["user"]["id"])
        user.is_staff = True
        db.commit()
    finally:
        db.close()


def test_admin_area_is_staff_only(client, account):
    response = client.get("/api/v1/admin/status", headers=account["headers"])
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


def test_admin_status_and_user_lookup(client, account):
    make_staff(account)
    status = client.get("/api/v1/admin/status", headers=account["headers"])
    assert status.status_code == 200, status.text
    body = status.json()
    assert "queue" in body and "workers" in body
    assert body["users"] >= 1

    found = client.get(
        "/api/v1/admin/users", params={"q": "creator"}, headers=account["headers"]
    )
    assert found.status_code == 200
    assert found.json()[0]["email"] == "creator@example.com"

    toggled = client.patch(
        f"/api/v1/admin/users/{account['user']['id']}/staff",
        json={"is_staff": False},
        headers=account["headers"],
    )
    assert toggled.status_code == 400
    assert toggled.json()["error"]["code"] == "cannot_demote_self"


def test_admin_can_retry_a_failed_job(client, account):
    make_staff(account)
    db = SessionLocal()
    try:
        job = enqueue(
            db,
            workspace_id=account["workspace_id"],
            job_type="probe_asset",
            payload={"asset_id": "missing"},
        )
        mark_failed(db, job, code="probe_failed", message="The probe failed.", retryable=False)
        job_id = job.id
    finally:
        db.close()

    listed = client.get(
        "/api/v1/admin/jobs", params={"status": "failed"}, headers=account["headers"]
    )
    assert listed.status_code == 200
    assert any(item["id"] == job_id for item in listed.json())

    retried = client.post(
        f"/api/v1/admin/jobs/{job_id}/retry", headers=account["headers"]
    )
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "pending"


def test_staff_media_access_needs_reason_and_is_logged_in_admin(client, account):
    db = SessionLocal()
    try:
        asset = Asset(
            workspace_id=account["workspace_id"],
            project_id=None,
            asset_type="rendered_clip",
            storage_key=f"workspaces/{account['workspace_id']}/render/staff-check.mp4",
            original_filename="staff-check.mp4",
            mime_type="video/mp4",
            processing_status="ready",
        )
        db.add(asset)
        db.commit()
        asset_id = asset.id
    finally:
        db.close()
    get_storage().save_bytes(
        f"workspaces/{account['workspace_id']}/render/staff-check.mp4", b"media-bytes" * 100
    )

    # A normal user cannot use the staff media access route.
    denied = client.post(
        f"/api/v1/admin/assets/{asset_id}/access",
        json={"reason": "Need to check the clip"},
        headers=account["headers"],
    )
    assert denied.status_code == 403

    make_staff(account)
    missing = client.post(
        f"/api/v1/admin/assets/{asset_id}/access",
        json={"reason": ""},
        headers=account["headers"],
    )
    assert missing.status_code == 422

    allowed = client.post(
        f"/api/v1/admin/assets/{asset_id}/access",
        json={"reason": "Checking a takedown notice"},
        headers=account["headers"],
    )
    assert allowed.status_code == 200, allowed.text
    body = allowed.json()
    assert body["reason"] == "Checking a takedown notice"
    signed = client.get(body["url"].split("http://testserver")[-1])
    assert signed.status_code == 200
    assert signed.content.startswith(b"media-bytes")

    status = client.get("/api/v1/admin/status", headers=account["headers"])
    assert status.status_code == 200, status.text
    entries = status.json()["staff_media_access"]
    assert entries
    assert entries[0]["asset_id"] == asset_id
    assert entries[0]["reason"] == "Checking a takedown notice"
    assert entries[0]["actor_user_id"] == account["user"]["id"]

    db = SessionLocal()
    try:
        from app.models import AuditLog

        row = db.query(AuditLog).filter_by(action="staff.media_accessed", resource_id=asset_id).one()
        assert "Checking a takedown notice" in (row.metadata_json or "")
    finally:
        db.close()


def test_workspace_job_list_is_scoped(client, account):
    other = client.post(
        "/api/v1/auth/signup",
        json={"email": "other@example.com", "password": "correct-horse", "display_name": "Other"},
    ).json()
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}
    other_ws = client.get("/api/v1/workspaces", headers=other_headers).json()[0]["workspace"]["id"]

    db = SessionLocal()
    try:
        mine_job = enqueue(db, workspace_id=account["workspace_id"], job_type="probe_asset", payload={})
        mark_failed(db, mine_job, code="probe_failed", message="Mine failed.", retryable=False)
        other_job = enqueue(db, workspace_id=other_ws, job_type="probe_asset", payload={})
        mark_failed(db, other_job, code="probe_failed", message="Theirs failed.", retryable=False)
        other_job_id = other_job.id
    finally:
        db.close()

    mine = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/system/jobs",
        params={"status": "failed"},
        headers=account["headers"],
    )
    assert mine.status_code == 200
    assert [item["id"] for item in mine.json()] == [mine_job.id]

    theirs = client.get(
        f"/api/v1/workspaces/{other_ws}/system/jobs",
        params={"status": "failed"},
        headers=other_headers,
    )
    assert theirs.status_code == 200
    assert [item["id"] for item in theirs.json()] == [other_job_id]

    mine_status = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/system/status", headers=account["headers"]
    )
    assert mine_status.status_code == 200
    assert mine_status.json()["queue"]["failed"] == 1
    assert mine_status.json()["queue"]["by_status"].get("failed") == 1

    theirs_status = client.get(
        f"/api/v1/workspaces/{other_ws}/system/status", headers=other_headers
    )
    assert theirs_status.json()["queue"]["failed"] == 1
    assert theirs_status.json()["queue"]["by_status"].get("failed") == 1

    # Add a second failed job in the other workspace; mine must stay at one.
    db = SessionLocal()
    try:
        extra = enqueue(db, workspace_id=other_ws, job_type="probe_asset", payload={})
        mark_failed(db, extra, code="probe_failed", message="Extra failed.", retryable=False)
    finally:
        db.close()
    mine_again = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/system/status", headers=account["headers"]
    )
    assert mine_again.json()["queue"]["failed"] == 1
    assert mine_again.json()["queue"]["by_status"]["failed"] == 1

    # A member cannot list another workspace's jobs at all.
    forbidden = client.get(
        f"/api/v1/workspaces/{other_ws}/system/jobs", headers=account["headers"]
    )
    assert forbidden.status_code == 404

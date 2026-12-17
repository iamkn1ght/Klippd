"""Privacy flow tests: export, purge and account deletion."""

from __future__ import annotations

import json

from app.db import SessionLocal
from app.models import Asset, Project, SocialConnection, User


def test_workspace_export_hides_tokens_and_lists_projects(client, account):
    workspace = account["workspace_id"]
    headers = account["headers"]
    created = client.post(
        f"/api/v1/workspaces/{workspace}/projects",
        json={"title": "Export me"},
        headers=headers,
    )
    assert created.status_code == 201, created.text

    response = client.get(f"/api/v1/workspaces/{workspace}/export", headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/json")
    payload = json.loads(response.content)
    assert payload["export_format"] == "klippd-workspace-export-v1"
    assert [project["title"] for project in payload["projects"]] == ["Export me"]
    assert "connections" in payload
    assert "token" not in response.text.lower()


def test_export_requires_admin(client, account):
    workspace = account["workspace_id"]
    db = SessionLocal()
    try:
        from app.models import WorkspaceMember

        membership = db.query(WorkspaceMember).filter_by(workspace_id=workspace).one()
        membership.role = "viewer"
        db.commit()
    finally:
        db.close()
    response = client.get(f"/api/v1/workspaces/{workspace}/export", headers=account["headers"])
    assert response.status_code == 403


def test_account_export_contains_workspaces(client, account):
    response = client.get("/api/v1/account/export", headers=account["headers"])
    assert response.status_code == 200, response.text
    payload = json.loads(response.content)
    assert payload["export_format"] == "klippd-account-export-v1"
    assert payload["workspaces"][0]["role"] == "owner"


def test_purge_project_removes_rows_and_files(client, account):
    workspace = account["workspace_id"]
    headers = account["headers"]
    project = client.post(
        f"/api/v1/workspaces/{workspace}/projects",
        json={"title": "Purge me"},
        headers=headers,
    ).json()

    db = SessionLocal()
    try:
        asset = Asset(
            workspace_id=workspace,
            project_id=project["id"],
            asset_type="source_video",
            storage_key=f"workspaces/{workspace}/projects/{project['id']}/source/clip.mp4",
            processing_status="ready",
        )
        db.add(asset)
        db.commit()
    finally:
        db.close()

    response = client.post(
        f"/api/v1/workspaces/{workspace}/projects/{project['id']}/purge",
        json={"confirm": True},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["purged"] is True

    db = SessionLocal()
    try:
        assert db.get(Project, project["id"]) is None
        assert db.query(Asset).filter_by(project_id=project["id"]).count() == 0
    finally:
        db.close()


def test_delete_account_needs_the_right_password(client, account):
    response = client.request(
        "DELETE",
        "/api/v1/account",
        json={"password": "wrong-password", "confirm": True},
        headers=account["headers"],
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "password_mismatch"

    response = client.request(
        "DELETE",
        "/api/v1/account",
        json={"password": "correct-horse", "confirm": True},
        headers=account["headers"],
    )
    assert response.status_code == 200, response.text
    assert response.json()["deleted"] is True

    # The token no longer works and the email is freed of personal data.
    after = client.get("/api/v1/auth/me", headers=account["headers"])
    assert after.status_code == 401
    db = SessionLocal()
    try:
        assert db.query(User).filter(User.email == "creator@example.com").count() == 0
    finally:
        db.close()


def test_deleted_workspace_data_is_gone(client, account):
    workspace = account["workspace_id"]
    client.post(
        f"/api/v1/workspaces/{workspace}/projects",
        json={"title": "Workspace purge"},
        headers=account["headers"],
    )
    db = SessionLocal()
    try:
        db.add(
            SocialConnection(
                workspace_id=workspace,
                connected_by_user_id=account["user"]["id"],
                platform_key="tiktok",
                provider_account_id="acc-purge",
                connection_status="not_connected",
                granted_scopes="",
                provider_metadata_json="{}",
            )
        )
        db.commit()
    finally:
        db.close()

    response = client.post(
        f"/api/v1/workspaces/{workspace}/purge",
        json={"confirm": True},
        headers=account["headers"],
    )
    assert response.status_code == 200, response.text

    db = SessionLocal()
    try:
        assert db.query(SocialConnection).filter_by(workspace_id=workspace).count() == 0
    finally:
        db.close()

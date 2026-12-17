"""Upload, processing pipeline, review and approval rules."""

from __future__ import annotations

from conftest import create_project_with_video, drain_jobs


def test_manual_transcript_starts_analysis(client, account):
    data = create_project_with_video(client, account, target_clips=5)
    project = data["project"]
    workspace = data["workspace"]
    headers = account["headers"]
    drain_jobs()

    lines = [
        {"start_ms": 0, "end_ms": 1500, "text": "This is a real transcript written by a person."},
        {"start_ms": 1600, "end_ms": 3200, "text": "The pipeline continues from the analysis step."},
        {"start_ms": 3300, "end_ms": 5000, "text": "No invented text is created by the server."},
    ]
    created = client.post(
        f"/api/v1/workspaces/{workspace}/projects/{project['id']}/transcript",
        json={"segments": lines, "language": "en"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["provider"] == "manual"
    assert len(body["segments"]) == 3

    drain_jobs()
    clips = client.get(
        f"/api/v1/workspaces/{workspace}/projects/{project['id']}/clips", headers=headers
    ).json()
    assert clips, "the manual transcript must lead to rendered clips"
    stored = client.get(
        f"/api/v1/workspaces/{workspace}/projects/{project['id']}/transcript", headers=headers
    ).json()
    assert stored["segments"][0]["text"] == lines[0]["text"]



def test_upload_requires_rights_confirmation(client, account):
    workspace = account["workspace_id"]
    project = client.post(
        f"/api/v1/workspaces/{workspace}/projects",
        json={"title": "No rights"},
        headers=account["headers"],
    ).json()
    response = client.post(
        f"/api/v1/workspaces/{workspace}/projects/{project['id']}/uploads",
        json={"filename": "a.mp4", "mime_type": "video/mp4", "size": 1000, "rights_confirmed": False},
        headers=account["headers"],
    )
    assert response.status_code == 422


def test_upload_rejects_unknown_mime(client, account):
    workspace = account["workspace_id"]
    project = client.post(
        f"/api/v1/workspaces/{workspace}/projects",
        json={"title": "Bad type"},
        headers=account["headers"],
    ).json()
    response = client.post(
        f"/api/v1/workspaces/{workspace}/projects/{project['id']}/uploads",
        json={"filename": "a.txt", "mime_type": "text/plain", "size": 10, "rights_confirmed": True},
        headers=account["headers"],
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unsupported_media_type"


def test_pipeline_produces_clips(client, account, fake_transcriber):
    created = create_project_with_video(client, account)
    project_id = created["project"]["id"]
    workspace = created["workspace"]
    headers = account["headers"]

    processed = drain_jobs()
    assert processed >= 5

    project = client.get(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}", headers=headers
    ).json()
    assert project["status"] == "ready_for_review", project

    clips = client.get(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}/clips", headers=headers
    ).json()
    assert 1 <= len(clips) <= 2
    for clip in clips:
        assert clip["status"] == "ready_for_review"
        assert clip["rendered_asset_id"]

    candidates = client.get(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}/candidates", headers=headers
    ).json()
    assert len(candidates) == len(clips)
    assert candidates[0]["rationale"]

    # The rendered file is a real, downloadable video.
    asset_id = clips[0]["rendered_asset_id"]
    link = client.get(f"/api/v1/assets/{asset_id}/download-url", headers=headers).json()
    download = client.get(link["url"].split("http://testserver")[-1])
    assert download.status_code == 200
    assert len(download.content) > 1000

    summary = client.get(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}/review-summary", headers=headers
    ).json()
    assert summary["awaiting_review"] == len(clips)


def test_approval_and_edit_invalidation(client, account, fake_transcriber):
    created = create_project_with_video(client, account)
    project_id = created["project"]["id"]
    workspace = created["workspace"]
    headers = account["headers"]
    drain_jobs()

    clips = client.get(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}/clips", headers=headers
    ).json()
    clip = clips[0]
    assert clip["approved_at"] is None

    approved = client.post(
        f"/api/v1/clips/{clip['id']}/approve",
        json={"confirm": True, "note": "Looks good"},
        headers=headers,
    )
    assert approved.status_code == 200, approved.text
    approved_body = approved.json()
    assert approved_body["status"] == "approved"
    assert approved_body["approved_at"]
    assert approved_body["approved_version_id"] == clip["current_version_id"]

    # A material edit must remove the approval and re-render.
    edited = client.patch(
        f"/api/v1/clips/{clip['id']}",
        json={"start_ms": clip["start_ms"] + 200},
        headers=headers,
    )
    assert edited.status_code == 200, edited.text
    body = edited.json()
    assert body["approved_at"] is None
    assert body["approved_by"] is None
    assert body["status"] in {"rendering", "ready_for_review"}

    drain_jobs(10)
    refreshed = client.get(f"/api/v1/clips/{clip['id']}", headers=headers).json()
    assert refreshed["status"] == "ready_for_review"
    assert refreshed["current_version_id"] != clip["current_version_id"]


def test_revoke_and_reject(client, account, fake_transcriber):
    created = create_project_with_video(client, account)
    project_id = created["project"]["id"]
    workspace = created["workspace"]
    headers = account["headers"]
    drain_jobs()

    clips = client.get(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}/clips", headers=headers
    ).json()
    clip = clips[0]
    client.post(f"/api/v1/clips/{clip['id']}/approve", json={"confirm": True}, headers=headers)

    revoked = client.post(f"/api/v1/clips/{clip['id']}/revoke-approval", headers=headers)
    assert revoked.status_code == 200
    assert revoked.json()["approved_at"] is None

    rejected = client.post(
        f"/api/v1/clips/{clip['id']}/reject",
        json={"reason": "Off topic"},
        headers=headers,
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"

    # Rejecting an unrendered or published clip is refused with a clear code.
    again = client.post(f"/api/v1/clips/{clip['id']}/reject", json={}, headers=headers)
    assert again.status_code == 409


def test_bulk_approve(client, account, fake_transcriber):
    created = create_project_with_video(client, account)
    project_id = created["project"]["id"]
    workspace = created["workspace"]
    headers = account["headers"]
    drain_jobs()

    clips = client.get(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}/clips", headers=headers
    ).json()
    ids = [clip["id"] for clip in clips]
    response = client.post("/api/v1/clips/bulk-approve", json={"clip_ids": ids}, headers=headers)
    assert response.status_code == 200, response.text
    assert all(item["status"] == "approved" for item in response.json())

    project = client.get(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}", headers=headers
    ).json()
    assert project["status"] in {"approved", "partially_approved"}


def test_project_requires_membership(client, account, fake_transcriber):
    created = create_project_with_video(client, account)
    from conftest import signup

    outsider = signup(client, email="outsider@example.com")
    project_id = created["project"]["id"]
    response = client.get(f"/api/v1/clips/{project_id}", headers=outsider["headers"])
    assert response.status_code == 404

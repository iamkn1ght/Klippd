"""Connection, confirmation, publishing and duplicate protection."""

from __future__ import annotations

from conftest import create_project_with_video, drain_jobs, signup


def connect(client, account) -> dict:
    workspace = account["workspace_id"]
    headers = account["headers"]
    start = client.post(
        f"/api/v1/workspaces/{workspace}/social-connections/tiktok/authorize",
        headers=headers,
    )
    assert start.status_code == 200, start.text
    state = start.json()["authorization_url"].split("state=")[-1]
    callback = client.get(f"/api/v1/social-connections/tiktok/callback?code=good-code&state={state}")
    assert callback.status_code == 200, callback.text
    connections = client.get(
        f"/api/v1/workspaces/{workspace}/social-connections", headers=headers
    ).json()
    assert len(connections) == 1
    return connections[0]


def ready_clip(client, account, fake_transcriber) -> tuple[dict, dict, dict]:
    created = create_project_with_video(client, account, target_clips=5)
    drain_jobs()
    clips = client.get(
        f"/api/v1/workspaces/{created['workspace']}/projects/{created['project']['id']}/clips",
        headers=account["headers"],
    ).json()
    return created, clips[0], clips


def test_publish_requires_approval(client, account, fake_transcriber, fake_provider):
    created, clip, _ = ready_clip(client, account, fake_transcriber)
    connection = connect(client, account)
    response = client.post(
        f"/api/v1/clips/{clip['id']}/publish-confirmations",
        json={"connection_id": connection["id"], "post_text": "Hello", "confirm": True},
        headers=account["headers"],
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "clip_not_approved"


def test_publish_success_and_duplicate_block(client, account, fake_transcriber, fake_provider):
    created, clip, _ = ready_clip(client, account, fake_transcriber)
    connection = connect(client, account)
    headers = account["headers"]

    approved = client.post(
        f"/api/v1/clips/{clip['id']}/approve", json={"confirm": True}, headers=headers
    )
    assert approved.status_code == 200

    preview = client.post(
        f"/api/v1/clips/{clip['id']}/publish-previews",
        json={"connection_id": connection["id"], "post_text": "Big news", "hashtags": ["clip", "video"]},
        headers=headers,
    )
    assert preview.status_code == 200
    assert preview.json()["publish_mode"] == "direct"
    assert "#clip" in preview.json()["post_text"]

    response = client.post(
        f"/api/v1/clips/{clip['id']}/publish-confirmations",
        json={
            "connection_id": connection["id"],
            "post_text": "Big news",
            "hashtags": ["clip"],
            "confirm": True,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    post = response.json()
    assert post["status"] == "queued"

    drain_jobs(10)
    refreshed = client.get(f"/api/v1/social-posts/{post['id']}", headers=headers).json()
    assert refreshed["status"] == "published", refreshed
    assert refreshed["platform_post_id"]
    assert refreshed["platform_post_url"]
    assert len(fake_provider.published) == 1

    again = client.post(
        f"/api/v1/clips/{clip['id']}/publish-confirmations",
        json={"connection_id": connection["id"], "post_text": "Big news", "confirm": True},
        headers=headers,
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "already_scheduled"


def test_publish_requires_explicit_confirmation(client, account, fake_transcriber, fake_provider):
    created, clip, _ = ready_clip(client, account, fake_transcriber)
    connection = connect(client, account)
    client.post(f"/api/v1/clips/{clip['id']}/approve", json={"confirm": True}, headers=account["headers"])
    response = client.post(
        f"/api/v1/clips/{clip['id']}/publish-confirmations",
        json={"connection_id": connection["id"], "post_text": "Hi", "confirm": False},
        headers=account["headers"],
    )
    assert response.status_code == 422


def test_platform_rejection_can_be_retried(client, account, fake_transcriber, fake_provider):
    created, clip, _ = ready_clip(client, account, fake_transcriber)
    fake_provider.fail_publish = True
    connection = connect(client, account)
    headers = account["headers"]
    client.post(f"/api/v1/clips/{clip['id']}/approve", json={"confirm": True}, headers=headers)

    post = client.post(
        f"/api/v1/clips/{clip['id']}/publish-confirmations",
        json={"connection_id": connection["id"], "post_text": "Will fail", "confirm": True},
        headers=headers,
    ).json()
    drain_jobs(6)
    failed = client.get(f"/api/v1/social-posts/{post['id']}", headers=headers).json()
    assert failed["status"] == "failed"
    assert failed["last_error_message"]
    assert failed["platform_post_id"] is None

    # The platform explicitly rejected the post, so a retry is safe.
    fake_provider.fail_publish = False
    retry = client.post(f"/api/v1/social-posts/{post['id']}/retry", headers=headers)
    assert retry.status_code == 200, retry.text
    assert retry.json()["status"] == "queued"
    drain_jobs(6)
    published = client.get(f"/api/v1/social-posts/{post['id']}", headers=headers).json()
    assert published["status"] == "published"


def test_unknown_outcome_requires_reconcile(client, account, fake_transcriber, fake_provider):
    created, clip, _ = ready_clip(client, account, fake_transcriber)
    fake_provider.fail_with_network = True
    connection = connect(client, account)
    headers = account["headers"]
    client.post(f"/api/v1/clips/{clip['id']}/approve", json={"confirm": True}, headers=headers)

    post = client.post(
        f"/api/v1/clips/{clip['id']}/publish-confirmations",
        json={"connection_id": connection["id"], "post_text": "Unknown", "confirm": True},
        headers=headers,
    ).json()
    drain_jobs(6)
    failed = client.get(f"/api/v1/social-posts/{post['id']}", headers=headers).json()
    assert failed["status"] == "outcome_unknown"
    assert failed["last_error_code"] == "network_error"

    # The platform may have accepted the video: a blind retry is refused.
    retry = client.post(f"/api/v1/social-posts/{post['id']}/retry", headers=headers)
    assert retry.status_code == 409
    assert retry.json()["error"]["code"] == "outcome_unknown"
    assert fake_provider.published == []


def test_scheduled_post_can_be_cancelled(client, account, fake_transcriber, fake_provider):
    created, clip, _ = ready_clip(client, account, fake_transcriber)
    connection = connect(client, account)
    headers = account["headers"]
    client.post(f"/api/v1/clips/{clip['id']}/approve", json={"confirm": True}, headers=headers)

    post = client.post(
        f"/api/v1/clips/{clip['id']}/publish-confirmations",
        json={
            "connection_id": connection["id"],
            "post_text": "Later",
            "scheduled_at": "2030-01-01T10:00:00+00:00",
            "confirm": True,
        },
        headers=headers,
    )
    assert post.status_code == 201, post.text
    assert post.json()["status"] == "scheduled"

    cancelled = client.post(f"/api/v1/social-posts/{post.json()['id']}/cancel", headers=headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert fake_provider.published == []


def test_connection_is_workspace_scoped(client, account, fake_transcriber, fake_provider):
    created, clip, _ = ready_clip(client, account, fake_transcriber)
    connection = connect(client, account)
    other = signup(client, email="other@example.com")
    response = client.get(
        f"/api/v1/social-connections/{connection['id']}/status", headers=other["headers"]
    )
    assert response.status_code == 404


def test_unconfigured_platform_reports_setup_state(client, account):
    from app.providers.social.registry import clear_provider_overrides

    clear_provider_overrides()
    workspace = account["workspace_id"]
    response = client.post(
        f"/api/v1/workspaces/{workspace}/social-connections/tiktok/authorize",
        headers=account["headers"],
    )
    assert response.status_code == 409
    body = response.json()["error"]
    assert body["code"] == "provider_not_configured"
    assert "KLIPPD_TIKTOK_CLIENT_KEY" in body["message"]

    statuses = client.get(
        f"/api/v1/workspaces/{workspace}/social-platforms", headers=account["headers"]
    ).json()
    assert statuses[0]["configured"] is False


def test_caption_limit_is_enforced(client, account, fake_transcriber, fake_provider):
    created, clip, _ = ready_clip(client, account, fake_transcriber)
    connection = connect(client, account)
    headers = account["headers"]
    client.post(f"/api/v1/clips/{clip['id']}/approve", json={"confirm": True}, headers=headers)
    response = client.post(
        f"/api/v1/clips/{clip['id']}/publish-confirmations",
        json={"connection_id": connection["id"], "post_text": "x" * 2300, "confirm": True},
        headers=headers,
    )
    assert response.status_code == 422

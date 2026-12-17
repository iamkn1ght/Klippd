"""Publishing safety: the outcome_unknown state and the fake provider modes."""

from __future__ import annotations

from conftest import create_project_with_video, drain_jobs

from app.providers.social.fake import FakeProvider
from app.providers.social.registry import set_provider_override


def use_fake(mode: str) -> FakeProvider:
    provider = FakeProvider(mode)
    provider.key = "tiktok"
    set_provider_override(provider)
    return provider


def connect(client, account) -> dict:
    workspace = account["workspace_id"]
    start = client.post(
        f"/api/v1/workspaces/{workspace}/social-connections/tiktok/authorize",
        headers=account["headers"],
    )
    assert start.status_code == 200, start.text
    state = start.json()["authorization_url"].split("state=")[-1]
    callback = client.get(f"/api/v1/social-connections/tiktok/callback?code=good-code&state={state}")
    assert callback.status_code == 200, callback.text
    return client.get(
        f"/api/v1/workspaces/{workspace}/social-connections", headers=account["headers"]
    ).json()[0]


def ready_post(client, account, fake_transcriber) -> tuple[dict, dict]:
    created = create_project_with_video(client, account, target_clips=5)
    drain_jobs()
    clips = client.get(
        f"/api/v1/workspaces/{created['workspace']}/projects/{created['project']['id']}/clips",
        headers=account["headers"],
    ).json()
    clip = clips[0]
    client.post(
        f"/api/v1/clips/{clip['id']}/approve", json={"confirm": True}, headers=account["headers"]
    )
    connection = connect(client, account)
    post = client.post(
        f"/api/v1/clips/{clip['id']}/publish-confirmations",
        json={"connection_id": connection["id"], "post_text": "Safety check", "confirm": True},
        headers=account["headers"],
    )
    assert post.status_code == 201, post.text
    return connection, post.json()


def test_timeout_before_accept_marks_outcome_unknown(client, account, fake_transcriber):
    use_fake("timeout")
    connection, post = ready_post(client, account, fake_transcriber)
    drain_jobs(6)
    current = client.get(f"/api/v1/social-posts/{post['id']}", headers=account["headers"]).json()
    assert current["status"] == "outcome_unknown"
    assert current["last_error_code"] == "timeout"

    retry = client.post(f"/api/v1/social-posts/{post['id']}/retry", headers=account["headers"])
    assert retry.status_code == 409
    assert retry.json()["error"]["code"] == "outcome_unknown"


def test_timeout_after_accept_is_never_retried(client, account, fake_transcriber):
    provider = use_fake("timeout_after_accept")
    connection, post = ready_post(client, account, fake_transcriber)
    drain_jobs(6)
    assert len(provider.accepted) == 1
    current = client.get(f"/api/v1/social-posts/{post['id']}", headers=account["headers"]).json()
    assert current["status"] == "outcome_unknown"
    assert current["platform_post_id"] is None

    blocked = client.post(f"/api/v1/social-posts/{post['id']}/retry", headers=account["headers"])
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "outcome_unknown"
    assert len(provider.accepted) == 1


def test_person_can_resolve_a_checked_outcome(client, account, fake_transcriber):
    use_fake("timeout_after_accept")
    connection, post = ready_post(client, account, fake_transcriber)
    drain_jobs(6)

    resolved = client.post(
        f"/api/v1/social-posts/{post['id']}/resolve",
        json={
            "published": True,
            "platform_post_id": "fake-1",
            "post_url": "https://example.test/fake/fake-1",
            "confirm": True,
        },
        headers=account["headers"],
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "published"
    assert resolved.json()["platform_post_id"] == "fake-1"


def test_resolved_not_published_can_be_retried(client, account, fake_transcriber):
    provider = use_fake("timeout")
    connection, post = ready_post(client, account, fake_transcriber)
    drain_jobs(6)

    resolved = client.post(
        f"/api/v1/social-posts/{post['id']}/resolve",
        json={"published": False, "confirm": True},
        headers=account["headers"],
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "failed"

    provider.mode = "success"
    retried = client.post(f"/api/v1/social-posts/{post['id']}/retry", headers=account["headers"])
    assert retried.status_code == 200, retried.text
    drain_jobs(6)
    final = client.get(f"/api/v1/social-posts/{post['id']}", headers=account["headers"]).json()
    assert final["status"] == "published"


def test_platform_rejection_is_a_clear_failure(client, account, fake_transcriber):
    use_fake("fail")
    connection, post = ready_post(client, account, fake_transcriber)
    drain_jobs(6)
    current = client.get(f"/api/v1/social-posts/{post['id']}", headers=account["headers"]).json()
    assert current["status"] == "failed"
    assert current["last_error_code"] == "platform_rejected"


def test_fake_provider_modes_are_known():
    assert FakeProvider("bad-mode").mode == "success"
    for mode in ("success", "fail", "timeout", "timeout_after_accept"):
        assert FakeProvider(mode).mode == mode

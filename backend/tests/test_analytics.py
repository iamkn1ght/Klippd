"""Metric sync, honest availability and account trends."""

from __future__ import annotations

from conftest import create_project_with_video, drain_jobs

from test_publishing import connect


def published_post(client, account, fake_transcriber, fake_provider) -> dict:
    created = create_project_with_video(client, account, target_clips=5)
    drain_jobs()
    headers = account["headers"]
    clips = client.get(
        f"/api/v1/workspaces/{created['workspace']}/projects/{created['project']['id']}/clips",
        headers=headers,
    ).json()
    clip = clips[0]
    connection = connect(client, account)
    client.post(f"/api/v1/clips/{clip['id']}/approve", json={"confirm": True}, headers=headers)
    post = client.post(
        f"/api/v1/clips/{clip['id']}/publish-confirmations",
        json={"connection_id": connection["id"], "post_text": "Metrics please", "confirm": True},
        headers=headers,
    ).json()
    drain_jobs(10)
    return {"post": post, "connection": connection, "workspace": created["workspace"], "clip": clip}


def test_metrics_sync_and_missing_values(client, account, fake_transcriber, fake_provider):
    data = published_post(client, account, fake_transcriber, fake_provider)
    headers = account["headers"]
    workspace = data["workspace"]

    sync = client.post(
        f"/api/v1/social-connections/{data['connection']['id']}/sync", headers=headers
    )
    assert sync.status_code == 200
    drain_jobs(10)

    metrics = client.get(f"/api/v1/social-posts/{data['post']['id']}/metrics", headers=headers).json()
    assert metrics["metrics"]["views"] == 1200
    assert metrics["metrics"]["likes"] == 90
    # A metric the platform does not return is null and listed as unavailable.
    assert metrics["metrics"]["saves"] is None
    assert "saves" in metrics["unavailable"]
    assert metrics["captured_at"]

    overview = client.get(
        f"/api/v1/workspaces/{workspace}/analytics/overview", headers=headers
    ).json()
    assert overview["published_posts"] == 1
    assert overview["total_views"] == 1200
    assert overview["total_likes"] == 90
    assert "views" in overview["metrics_available"]

    accounts = client.get(
        f"/api/v1/workspaces/{workspace}/analytics/accounts", headers=headers
    ).json()
    assert accounts[0]["current_followers"] == 4321
    assert accounts[0]["series"]

    export = client.get(f"/api/v1/workspaces/{workspace}/analytics/export", headers=headers)
    assert export.status_code == 200
    assert "views" in export.text.splitlines()[0]


def test_no_posts_gives_empty_overview_with_explanation(client, account, fake_transcriber, fake_provider):
    headers = account["headers"]
    overview = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/analytics/overview", headers=headers
    ).json()
    assert overview["total_posts"] == 0
    assert overview["total_views"] is None
    assert overview["unavailable_notes"]


def test_metrics_before_publication_are_empty(client, account, fake_transcriber, fake_provider):
    data = published_post(client, account, fake_transcriber, fake_provider)
    headers = account["headers"]
    metrics = client.get(f"/api/v1/social-posts/{data['post']['id']}/metrics", headers=headers).json()
    # No sync yet: nothing is invented.
    assert metrics["captured_at"] is None
    assert metrics["metrics"]["views"] is None
    assert metrics["unavailable"]

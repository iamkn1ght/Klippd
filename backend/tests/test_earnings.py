"""Submissions and earnings arithmetic."""

from __future__ import annotations

from test_campaigns import make_campaign, make_clip


def test_earnings_follow_the_campaign_rules(client, account):
    campaign = make_campaign(client, account, rate_per_1k=4.0, min_payout=1.0, cap_per_clip=40.0)
    project = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/projects",
        json={"title": "Earnings project", "campaign_id": campaign["id"]},
        headers=account["headers"],
    ).json()
    clip_id = make_clip(account, project["id"])
    base = f"/api/v1/workspaces/{account['workspace_id']}/submissions"

    def submit(views, status="approved"):
        response = client.post(
            base,
            json={
                "clip_id": clip_id,
                "campaign_id": campaign["id"],
                "platform": "tiktok",
                "post_url": f"https://example.test/{views}",
                "status": status,
                "views": views,
            },
            headers=account["headers"],
        )
        assert response.status_code == 201, response.text
        return response.json()

    low = submit(100)  # 0.40, below the 1.00 minimum
    middle = submit(600)  # 2.40
    huge = submit(20_000)  # capped at 40.00

    assert low["estimated_earnings"] == 0.0
    assert middle["estimated_earnings"] == 2.4
    assert huge["estimated_earnings"] == 40.0

    summary = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/earnings", headers=account["headers"]
    )
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body["submissions"] == 3
    assert body["total_estimated"] == 42.4
    assert body["by_campaign"][0]["campaign"] == "Creator push"

    rejected = client.patch(
        f"/api/v1/submissions/{middle['id']}",
        json={"status": "rejected", "rejection_reason": "Watermark visible"},
        headers=account["headers"],
    )
    assert rejected.status_code == 200
    summary = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/earnings", headers=account["headers"]
    ).json()
    assert summary["rejection_reasons"] == [{"reason": "Watermark visible", "count": 1}]


def test_no_rate_means_no_estimate(client, account):
    campaign = make_campaign(client, account, rate_per_1k=None)
    project = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/projects",
        json={"title": "No rate project", "campaign_id": campaign["id"]},
        headers=account["headers"],
    ).json()
    clip_id = make_clip(account, project["id"])
    response = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/submissions",
        json={
            "clip_id": clip_id,
            "campaign_id": campaign["id"],
            "platform": "tiktok",
            "post_url": "https://example.test/x",
            "views": 5000,
        },
        headers=account["headers"],
    )
    assert response.status_code == 201
    assert response.json()["estimated_earnings"] is None
    summary = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/earnings", headers=account["headers"]
    ).json()
    assert summary["total_estimated"] is None
    assert summary["note"]


def test_missing_views_note_does_not_blame_the_rate(client, account):
    campaign = make_campaign(client, account, rate_per_1k=4.0)
    project = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/projects",
        json={"title": "No views project", "campaign_id": campaign["id"]},
        headers=account["headers"],
    ).json()
    clip_id = make_clip(account, project["id"])
    created = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/submissions",
        json={
            "clip_id": clip_id,
            "campaign_id": campaign["id"],
            "platform": "tiktok",
            "post_url": "https://example.test/no-views",
        },
        headers=account["headers"],
    )
    assert created.status_code == 201
    summary = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/earnings", headers=account["headers"]
    ).json()
    assert summary["total_estimated"] is None
    assert "view count" in summary["note"]
    assert "No campaign has a rate" not in summary["note"]


def test_submission_is_workspace_scoped(client, account):
    campaign = make_campaign(client, account)
    project = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/projects",
        json={"title": "Scope project", "campaign_id": campaign["id"]},
        headers=account["headers"],
    ).json()
    clip_id = make_clip(account, project["id"])
    other = client.post(
        "/api/v1/auth/signup",
        json={"email": "other-earnings@example.com", "password": "correct-horse", "display_name": "Other"},
    ).json()
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}
    response = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/submissions",
        json={
            "clip_id": clip_id,
            "campaign_id": campaign["id"],
            "platform": "tiktok",
            "post_url": "https://example.test/x",
        },
        headers=other_headers,
    )
    assert response.status_code == 404

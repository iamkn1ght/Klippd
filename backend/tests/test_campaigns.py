"""Campaign presets, project links and the requirement checker."""

from __future__ import annotations

from app.db import SessionLocal
from app.models import Clip


def make_campaign(client, account, **overrides) -> dict:
    payload = {
        "name": "Creator push",
        "platforms": ["tiktok"],
        "rate_per_1k": 4.0,
        "min_payout": 1.0,
        "cap_per_clip": 40.0,
        "min_len_s": 5,
        "max_len_s": 20,
        "required_hashtags": ["ad"],
        "required_caption_text": "Promo",
        "notes": "Fan page accounts only.",
    }
    payload.update(overrides)
    response = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/campaigns",
        json=payload,
        headers=account["headers"],
    )
    assert response.status_code == 201, response.text
    return response.json()


def make_clip(account: dict, project_id: str, *, duration_ms: int = 30_000) -> str:
    db = SessionLocal()
    try:
        clip = Clip(
            workspace_id=account["workspace_id"],
            project_id=project_id,
            title="A test clip",
            start_ms=0,
            end_ms=duration_ms,
            duration_ms=duration_ms,
            aspect_ratio="9:16",
            status="ready_for_review",
        )
        db.add(clip)
        db.commit()
        return clip.id
    finally:
        db.close()


def test_campaign_crud_and_project_link(client, account):
    campaign = make_campaign(client, account)
    assert campaign["required_hashtags"] == ["ad"]

    project = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/projects",
        json={"title": "Campaign project", "campaign_id": campaign["id"]},
        headers=account["headers"],
    )
    assert project.status_code == 201, project.text
    assert project.json()["campaign_id"] == campaign["id"]

    listed = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/campaigns", headers=account["headers"]
    )
    assert len(listed.json()) == 1

    removed = client.delete(
        f"/api/v1/workspaces/{account['workspace_id']}/campaigns/{campaign['id']}",
        headers=account["headers"],
    )
    assert removed.status_code == 204
    refreshed = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/projects/{project.json()['id']}",
        headers=account["headers"],
    )
    assert refreshed.json()["campaign_id"] is None


def test_requirement_check_reports_failures_and_unknowns(client, account):
    campaign = make_campaign(client, account, overlay_asset_id="overlay-asset-1")
    project = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/projects",
        json={"title": "Rules project", "campaign_id": campaign["id"]},
        headers=account["headers"],
    ).json()
    clip_id = make_clip(account, project["id"])

    response = client.get(f"/api/v1/clips/{clip_id}/requirements", headers=account["headers"])
    assert response.status_code == 200, response.text
    without_caption = response.json()
    names = {check["rule"]: check for check in without_caption["checks"]}
    assert names["Length"]["passed"] is False  # 30s is over the 20s maximum
    assert names["Required hashtags"]["passed"] is None
    assert without_caption["failed"] >= 1

    with_caption = client.get(
        f"/api/v1/clips/{clip_id}/requirements",
        params={"caption": "Promo code #ad", "platform": "tiktok"},
        headers=account["headers"],
    ).json()
    names = {check["rule"]: check for check in with_caption["checks"]}
    assert names["Required hashtags"]["passed"] is True
    assert names["Required text"]["passed"] is True
    assert names["Platform"]["passed"] is True
    assert names["Overlay"]["passed"] is False


def test_clip_count_range_is_five_to_fifty(client, account):
    project = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/projects",
        json={"title": "Range project"},
        headers=account["headers"],
    ).json()
    too_many = client.patch(
        f"/api/v1/workspaces/{account['workspace_id']}/projects/{project['id']}",
        json={"settings": {"target_clips": 60, "min_clip_seconds": 5, "max_clip_seconds": 30}},
        headers=account["headers"],
    )
    assert too_many.status_code == 422
    allowed = client.patch(
        f"/api/v1/workspaces/{account['workspace_id']}/projects/{project['id']}",
        json={"settings": {"target_clips": 40, "min_clip_seconds": 5, "max_clip_seconds": 30}},
        headers=account["headers"],
    )
    assert allowed.status_code == 200
    assert allowed.json()["settings"]["target_clips"] == 40

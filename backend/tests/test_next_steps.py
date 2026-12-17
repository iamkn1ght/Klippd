"""Tests for time range, proxy, delete source, error tracking, statuses, derived states, flag."""

from __future__ import annotations

from types import SimpleNamespace

from app.config import get_settings
from app.db import SessionLocal
from app.models import Asset, UsageLedger
from conftest import create_project_with_video, drain_jobs
from test_campaigns import make_campaign, make_clip


def _manual_lines():
    texts = [
        "This is the first complete idea about building a product.",
        "The most important part is that you must listen to your users.",
        "Because they will tell you what is wrong in the first week.",
        "Here is the second idea, and it is about simple design.",
        "Never add a feature that you cannot explain in one sentence.",
        "The truth is that shipping early teaches you more than planning.",
    ]
    return [
        {"start_ms": index * 2000, "end_ms": (index + 1) * 2000, "text": text}
        for index, text in enumerate(texts)
    ]


def _set_range(client, account, project_id, start, end):
    response = client.patch(
        f"/api/v1/workspaces/{account['workspace_id']}/projects/{project_id}",
        json={
            "settings": {
                "target_clips": 5,
                "min_clip_seconds": 5,
                "max_clip_seconds": 9,
                "source_start_seconds": start,
                "source_end_seconds": end,
            }
        },
        headers=account["headers"],
    )
    assert response.status_code == 200, response.text


def test_time_range_limits_where_clips_are_cut(client, account):
    created = create_project_with_video(client, account)
    project_id = created["project"]["id"]
    workspace = created["workspace"]
    headers = account["headers"]
    _set_range(client, account, project_id, 0, 6)
    drain_jobs()
    posted = client.post(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}/transcript",
        json={"segments": _manual_lines(), "language": "en"},
        headers=headers,
    )
    assert posted.status_code == 201, posted.text
    drain_jobs()
    clips = client.get(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}/clips", headers=headers
    ).json()
    assert clips, "the chosen range must still produce a clip"
    assert all(clip["end_ms"] <= 6000 for clip in clips)


def test_bad_time_range_is_rejected(client, account):
    created = create_project_with_video(client, account)
    response = client.patch(
        f"/api/v1/workspaces/{account['workspace_id']}/projects/{created['project']['id']}",
        json={"settings": {"source_start_seconds": 20, "source_end_seconds": 10}},
        headers=account["headers"],
    )
    assert response.status_code == 422


def test_proxy_is_made_and_used_for_audio(client, account, fake_transcriber):
    created = create_project_with_video(client, account)
    source_id = created["asset"]["id"]
    drain_jobs()
    db = SessionLocal()
    try:
        source = db.get(Asset, source_id)
        assert source is not None and source.proxy_asset_id
        proxy = db.get(Asset, source.proxy_asset_id)
        assert proxy is not None and proxy.asset_type == "proxy_video"
        kinds = {row.kind for row in db.query(UsageLedger).filter_by(project_id=created["project"]["id"])}
        assert {"source_minute", "transcribe_minute", "render_minute"} <= kinds
    finally:
        db.close()
    clips = client.get(
        f"/api/v1/workspaces/{created['workspace']}/projects/{created['project']['id']}/clips",
        headers=account["headers"],
    ).json()
    assert clips, "the pipeline must still make clips when the proxy step runs"


def test_source_too_long_fails_with_plain_message(client, account, monkeypatch):
    from app.services import pipeline

    real = get_settings()
    monkeypatch.setattr(
        pipeline,
        "get_settings",
        lambda: SimpleNamespace(max_source_minutes=0.001, work_path=real.work_path),
    )
    created = create_project_with_video(client, account)
    drain_jobs(3)
    project = client.get(
        f"/api/v1/workspaces/{created['workspace']}/projects/{created['project']['id']}",
        headers=account["headers"],
    ).json()
    assert project["status"] == "failed"
    assert project["error_code"] == "source_too_long"
    assert "minute limit" in project["error_message"]


def test_delete_source_keeps_rendered_clips(client, account, fake_transcriber):
    created = create_project_with_video(client, account)
    workspace = created["workspace"]
    project_id = created["project"]["id"]
    headers = account["headers"]
    source_id = created["asset"]["id"]
    drain_jobs()
    clips = client.get(f"/api/v1/workspaces/{workspace}/projects/{project_id}/clips", headers=headers).json()
    assert clips
    rendered_id = clips[0]["rendered_asset_id"]

    removed = client.post(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}/delete-source",
        json={"confirm": True},
        headers=headers,
    )
    assert removed.status_code == 200, removed.text
    body = removed.json()
    assert body["deleted"] is True and body["assets_removed"] >= 1
    assert body["clips_kept"] == len(clips)

    assert client.get(f"/api/v1/assets/{source_id}/download-url", headers=headers).status_code == 404
    link = client.get(f"/api/v1/assets/{rendered_id}/download-url", headers=headers)
    assert link.status_code == 200
    download = client.get(link.json()["url"].split("http://testserver")[-1])
    assert download.status_code == 200 and len(download.content) > 1000


def test_error_tracking_sends_payload_when_configured(monkeypatch):
    from app import error_tracking

    calls = []
    monkeypatch.setattr(
        error_tracking.httpx, "post", lambda url, json=None, timeout=None: calls.append((url, json))
    )
    monkeypatch.setattr(
        error_tracking, "get_settings", lambda: SimpleNamespace(error_webhook_url="https://example.test/hook")
    )
    error_tracking.capture_exception(ValueError("boom"), where="unit-test")
    assert len(calls) == 1
    url, payload = calls[0]
    assert url == "https://example.test/hook"
    assert payload["error"] == "ValueError"
    assert payload["where"] == "unit-test"

    calls.clear()
    monkeypatch.setattr(error_tracking, "get_settings", lambda: SimpleNamespace(error_webhook_url=""))
    error_tracking.capture_exception(ValueError("quiet"), where="unit-test")
    assert calls == []


def test_submission_statuses_are_pending_approved_rejected(client, account):
    campaign = make_campaign(client, account)
    project = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/projects",
        json={"title": "Status project", "campaign_id": campaign["id"]},
        headers=account["headers"],
    ).json()
    clip_id = make_clip(account, project["id"])
    base = f"/api/v1/workspaces/{account['workspace_id']}/submissions"

    created = client.post(
        base,
        json={
            "clip_id": clip_id,
            "campaign_id": campaign["id"],
            "platform": "tiktok",
            "post_url": "https://example.test/status",
        },
        headers=account["headers"],
    )
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "pending"

    old_name = client.post(
        base,
        json={
            "clip_id": clip_id,
            "campaign_id": campaign["id"],
            "platform": "tiktok",
            "post_url": "https://example.test/status-old",
            "status": "accepted",
        },
        headers=account["headers"],
    )
    assert old_name.status_code == 422

    approved = client.patch(
        f"/api/v1/submissions/{created.json()['id']}",
        json={"status": "approved"},
        headers=account["headers"],
    )
    assert approved.status_code == 200 and approved.json()["status"] == "approved"

    summary = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/earnings", headers=account["headers"]
    ).json()
    assert "paid" not in summary
    assert "pending" in summary


def test_derived_project_states_are_read_from_clips():
    from app.services.projects import derive_project_status

    def clip(status):
        return SimpleNamespace(status=status)

    assert derive_project_status([clip("rendering"), clip("approved")]) is None
    assert derive_project_status([clip("approved"), clip("ready_for_review")]) == "partially_approved"
    assert derive_project_status([clip("approved"), clip("approved")]) == "approved"
    assert derive_project_status([clip("publishing")]) == "publishing"
    assert derive_project_status([clip("published")]) == "published"
    assert derive_project_status([clip("rejected"), clip("rejected")]) == "completed"


def test_partial_approval_is_derived_in_the_api(client, account, fake_transcriber):
    created = create_project_with_video(client, account, target_clips=5)
    workspace = created["workspace"]
    project_id = created["project"]["id"]
    headers = account["headers"]
    drain_jobs()
    clips = client.get(f"/api/v1/workspaces/{workspace}/projects/{project_id}/clips", headers=headers).json()
    assert clips, "the pipeline must make one clip"
    # Add a second clip still waiting for review, so partial approval can be derived.
    make_clip(account, project_id, duration_ms=8_000)
    first = client.post(
        f"/api/v1/clips/{clips[0]['id']}/approve", json={"confirm": True}, headers=headers
    )
    assert first.status_code == 200
    project = client.get(f"/api/v1/workspaces/{workspace}/projects/{project_id}", headers=headers).json()
    assert project["status"] == "partially_approved"


def test_tiktok_composer_fields_are_behind_a_flag(client, account, fake_transcriber, monkeypatch):
    from test_safety import ready_post, use_fake

    use_fake("success")
    connection, post = ready_post(client, account, fake_transcriber)
    clip_id = post["clip_id"]
    url = f"/api/v1/clips/{clip_id}/publish-previews"
    body = {"connection_id": connection["id"], "post_text": "Hello"}
    off = client.post(url, json=body, headers=account["headers"])
    assert off.status_code == 200, off.text
    assert off.json()["composer_fields"] is None

    monkeypatch.setattr(get_settings(), "feature_tiktok_composer", True)
    on = client.post(url, json=body, headers=account["headers"])
    assert on.status_code == 200, on.text
    fields = on.json()["composer_fields"]
    assert fields and fields["disclosure_default"] is False
    assert "SELF_ONLY" in fields["privacy_level_options"]

"""Reconciliation work: fixes, timeout, new fields, brief reader, earnings extras, usage."""

from __future__ import annotations

from datetime import date, timedelta

import httpx

from app.db import SessionLocal, utcnow
from app.models import ProcessingJob, Project
from test_campaigns import make_campaign, make_clip


def test_link_import_follows_redirect_without_url_attribute(monkeypatch):
    from app.services import imports

    class FakeResponse:
        def __init__(self, status_code, headers=None):
            self.status_code = status_code
            self.headers = headers or {}

        def close(self):
            return None

    class FakeClient:
        def __init__(self, *args, **kwargs):
            self.urls = []
            self.closed = False

        def build_request(self, method, url):
            assert isinstance(url, httpx.URL), "the request URL must be an httpx.URL"
            self.urls.append(str(url))
            return {"method": method, "url": str(url)}

        def send(self, request, stream=True):
            if len(self.urls) == 1:
                return FakeResponse(302, {"location": "https://example.com/final.mp4"})
            return FakeResponse(200, {"content-type": "video/mp4"})

        def close(self):
            self.closed = True

    fake = FakeClient()
    monkeypatch.setattr(imports.httpx, "Client", lambda *a, **k: fake)
    monkeypatch.setattr(imports, "validate_public_url", lambda url: httpx.URL(url))

    client, response = imports._open_public("https://example.com/video.mp4")
    assert response.status_code == 200
    assert client.urls == ["https://example.com/video.mp4", "https://example.com/final.mp4"]


def test_timed_out_job_fails_and_project_leaves_importing(client, account):
    from app.jobs import reap_timed_out_jobs, recover_stuck_projects

    project = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/projects",
        json={"title": "Stuck import"},
        headers=account["headers"],
    ).json()
    db = SessionLocal()
    try:
        row = db.get(Project, project["id"])
        old = utcnow() - timedelta(hours=3)
        row.status = "importing"
        row.updated_at = old
        job = ProcessingJob(
            workspace_id=account["workspace_id"],
            project_id=row.id,
            job_type="probe_asset",
            status="running",
            attempt_count=1,
            started_at=old,
        )
        db.add(job)
        db.commit()

        assert reap_timed_out_jobs(db) == 1
        db.refresh(job)
        db.refresh(row)
        assert job.status == "failed"
        assert job.error_code == "job_timeout"
        assert "minutes" in job.error_message
        assert row.status == "failed"
        assert row.error_code == "job_timeout"

        # A project left in importing with no job is also recovered.
        row.status = "importing"
        row.error_code = None
        row.error_message = None
        row.updated_at = old
        db.commit()
        assert recover_stuck_projects(db) == 1
        db.refresh(row)
        assert row.status == "failed"
        assert row.error_code == "stuck"
    finally:
        db.close()


def test_signup_needs_only_email_and_password(client):
    response = client.post(
        "/api/v1/auth/signup",
        json={"email": "solo@example.com", "password": "correct-horse"},
    )
    assert response.status_code == 201, response.text
    user = response.json()["user"]
    assert user["display_name"] == "solo"
    assert user["account_type"] == "creator"


def test_signup_accepts_age_and_account_type(client):
    response = client.post(
        "/api/v1/auth/signup",
        json={
            "email": "owner@example.com",
            "password": "correct-horse",
            "account_type": "campaign_owner",
            "date_of_birth": "1990-05-01",
        },
    )
    assert response.status_code == 201, response.text
    user = response.json()["user"]
    assert user["account_type"] == "campaign_owner"
    assert user["date_of_birth"] == "1990-05-01"


def test_signup_rejects_under_age(client):
    ten_years_ago = date.today().replace(year=date.today().year - 10).isoformat()
    response = client.post(
        "/api/v1/auth/signup",
        json={"email": "young@example.com", "password": "correct-horse", "date_of_birth": ten_years_ago},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "under_minimum_age"


def test_campaign_brief_fields_and_lifecycle(client, account):
    past = (utcnow() - timedelta(days=2)).isoformat()
    campaign = make_campaign(
        client,
        account,
        ends_at=past,
        allowed_formats=["9:16"],
        disclosure_hashtags=["ad"],
        overlay_allowed=False,
        unique_per_account=True,
        manual_checklist=["Show the app once"],
        theme_notes="Keep the hook in the first two seconds.\nMention the offer.",
    )
    assert campaign["effective_status"] == "in_review"
    assert campaign["allowed_formats"] == ["9:16"]
    assert campaign["overlay_allowed"] is False
    assert campaign["unique_per_account"] is True
    assert campaign["manual_checklist"] == ["Show the app once"]

    locked = make_campaign(client, account, name="Locked push", status="locked")
    assert locked["effective_status"] == "locked"

    project = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/projects",
        json={"title": "Rules project", "campaign_id": campaign["id"]},
        headers=account["headers"],
    ).json()
    clip_id = make_clip(account, project["id"], duration_ms=10_000)
    body = client.get(
        f"/api/v1/clips/{clip_id}/requirements",
        params={"caption": "Promo #ad", "platform": "tiktok"},
        headers=account["headers"],
    ).json()
    checks = {item["rule"]: item for item in body["checks"]}
    assert checks["Allowed format"]["passed"] is True
    assert checks["Disclosure hashtags"]["passed"] is True
    assert checks["Disclosure hashtags"]["kind"] == "auto"
    assert checks["One post per account"]["kind"] == "confirm"
    assert checks["One post per account"]["passed"] is None
    assert checks["Manual check"]["kind"] == "cannot"
    assert body["campaign_status"] == "in_review"
    assert any("ended" in warning for warning in body["warnings"])
    assert body["ranking_hints"][0] == "Keep the hook in the first two seconds."


def test_brief_preview_extracts_rules_without_saving(client, account):
    text = (
        "Vyro campaign brief.\n"
        "Post on TikTok and Instagram.\n"
        "Clips must be 15-45 seconds.\n"
        "Rate: $4 per 1000 views.\n"
        "Minimum payout $10.\n"
        "Cap $40 per clip.\n"
        "Use the hashtags #ad #vyro and say \"Promo code\" in the caption.\n"
        "One clip per account.\n"
        "No AI training.\n"
        "Campaign ends 2026-12-31.\n"
        "Editors must reply to comments.\n"
    )
    response = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/campaigns/brief-preview",
        json={"text": text},
        headers=account["headers"],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    rules = {item["rule"]: item["value"] for item in body["rules"]}
    assert rules["length_seconds"] == {"min_len_s": 15, "max_len_s": 45}
    assert rules["platforms"] == ["instagram", "tiktok"]
    assert rules["rate_per_1k"] == 4.0
    assert rules["min_payout"] == 10.0
    assert rules["cap_per_clip"] == 40.0
    assert "ad" in rules["required_hashtags"] and "vyro" in rules["required_hashtags"]
    assert rules["required_caption_text"] == "Promo code"
    assert rules["unique_per_account"] is True
    assert rules["ai_no_training_required"] is True
    assert rules["ends_at"] == "2026-12-31"
    assert all(item["needs_confirmation"] for item in body["rules"])
    assert any("reply to comments" in line for line in body["unclear"])

    listed = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/campaigns", headers=account["headers"]
    ).json()
    assert listed == []


def test_earnings_week_total_best_clip_and_duplicate_post(client, account):
    campaign = make_campaign(client, account)
    project = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/projects",
        json={"title": "Weekly project", "campaign_id": campaign["id"]},
        headers=account["headers"],
    ).json()
    clip_id = make_clip(account, project["id"])
    base = f"/api/v1/workspaces/{account['workspace_id']}/submissions"
    first = client.post(
        base,
        json={
            "clip_id": clip_id,
            "campaign_id": campaign["id"],
            "platform": "tiktok",
            "post_url": "https://example.test/one",
            "status": "approved",
            "views": 600,
        },
        headers=account["headers"],
    )
    assert first.status_code == 201, first.text

    duplicate = client.post(
        base,
        json={
            "clip_id": clip_id,
            "campaign_id": campaign["id"],
            "platform": "tiktok",
            "post_url": "https://example.test/one",
            "views": 10,
        },
        headers=account["headers"],
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "duplicate_post"

    second = client.post(
        base,
        json={
            "clip_id": clip_id,
            "campaign_id": campaign["id"],
            "platform": "youtube",
            "post_url": "https://example.test/two",
            "status": "approved",
            "views": 20_000,
        },
        headers=account["headers"],
    )
    assert second.status_code == 201
    summary = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/earnings", headers=account["headers"]
    ).json()
    assert summary["week_total"] == 42.4
    assert summary["best_clip"]["views"] == 20_000
    assert summary["best_clip"]["estimated"] == 40.0
    assert summary["duplicates"][0]["clip_id"] == clip_id
    assert summary["duplicates"][0]["platforms"] == ["tiktok", "youtube"]


def test_usage_ledger_records_minutes(client, account):
    from app.services import usage as usage_service

    db = SessionLocal()
    try:
        usage_service.record_usage(
            db, workspace_id=account["workspace_id"], kind="source_minute", quantity=12.5
        )
        usage_service.record_usage(
            db, workspace_id=account["workspace_id"], kind="render_minute", quantity=1.0
        )
    finally:
        db.close()
    response = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/usage", headers=account["headers"]
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source_minutes"] == 12.5
    assert body["by_kind"]["source_minute"] == 12.5
    assert body["by_kind"]["render_minute"] == 1.0
    assert body["monthly_cap_minutes"] is None

"""Source files are deleted automatically when an editor downloads the export pack."""

from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import select

from app.db import SessionLocal
from app.models import AuditLog
from tests.conftest import create_project_with_video, drain_jobs


def test_export_pack_deletes_source_by_default_but_can_be_turned_off(
    client, account, fake_transcriber, monkeypatch
):
    headers = account["headers"]
    created = create_project_with_video(client, account)
    workspace = created["workspace"]
    project_id = created["project"]["id"]
    source_id = created["asset"]["id"]
    drain_jobs()

    clips = client.get(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}/clips", headers=headers
    ).json()
    assert clips and clips[0]["rendered_asset_id"]
    rendered_id = clips[0]["rendered_asset_id"]

    processing = client.get(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}/processing", headers=headers
    )
    assert processing.status_code == 200, processing.text
    assert processing.json()["auto_delete_source_after_export"] is True

    # With the setting off, the export succeeds and the source stays.
    from app import config

    real_get_settings = config.get_settings
    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: SimpleNamespace(auto_delete_source_after_export=False),
    )
    off = client.get(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}/export-pack",
        headers=headers,
    )
    assert off.status_code == 200, off.text
    assert off.content.startswith(b"PK")
    still_there = client.get(f"/api/v1/assets/{source_id}/download-url", headers=headers)
    assert still_there.status_code == 200, still_there.text
    monkeypatch.setattr(config, "get_settings", real_get_settings)

    # With the default on, the export succeeds, then the source is deleted.
    pack = client.get(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}/export-pack",
        headers=headers,
    )
    assert pack.status_code == 200, pack.text
    assert pack.content.startswith(b"PK")
    assert pack.headers["content-disposition"].startswith("attachment;")

    source_gone = client.get(f"/api/v1/assets/{source_id}/download-url", headers=headers)
    assert source_gone.status_code == 404
    rendered = client.get(f"/api/v1/assets/{rendered_id}/download-url", headers=headers)
    assert rendered.status_code == 200, rendered.text
    download = client.get(rendered.json()["url"].split("http://testserver")[-1])
    assert download.status_code == 200 and len(download.content) > 1000

    db = SessionLocal()
    try:
        entries = list(
            db.scalars(
                select(AuditLog).where(
                    AuditLog.workspace_id == workspace,
                    AuditLog.action == "project.source_deleted",
                )
            )
        )
    finally:
        db.close()
    assert entries
    assert "automatic" in (entries[-1].metadata_json or "")
    assert "export_pack" in (entries[-1].metadata_json or "")

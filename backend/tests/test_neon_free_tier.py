"""Free-tier database and storage checks for Neon and a 1 GB storage cap."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

from app import db as db_module
from app.db import SessionLocal, normalize_database_url, wait_for_database
from app.models import Asset, User


def test_channel_binding_is_stripped_and_psycopg_driver_is_used():
    raw = (
        "postgresql://klippd:secret-pass@ep-example-pooler.us-east-2.aws.neon.tech/"
        "klippd?sslmode=require&channel_binding=require"
    )
    cleaned, removed = normalize_database_url(raw)
    assert removed is True
    assert "channel_binding" not in cleaned
    assert "sslmode=require" in cleaned
    assert "secret-pass" in cleaned
    assert cleaned.startswith("postgresql+psycopg://")

    already_psycopg, removed_again = normalize_database_url(
        "postgresql+psycopg://user:pass@host/db?channel_binding=require"
    )
    assert removed_again is True
    assert already_psycopg == "postgresql+psycopg://user:pass@host/db"


def test_postgres_engine_uses_small_pool_with_pre_ping(monkeypatch):
    fake_settings = SimpleNamespace(
        database_url="postgresql://user:pass@127.0.0.1:5432/klippd?channel_binding=require",
        database_pool_size=5,
        database_max_overflow=5,
        database_pool_recycle_seconds=300,
    )
    monkeypatch.setattr(db_module, "get_settings", lambda: fake_settings)
    engine = db_module._make_engine()
    try:
        assert engine.pool.size() == 5
        assert engine.pool._max_overflow == 5
        assert engine.pool._pre_ping is True
        assert engine.url.drivername == "postgresql+psycopg"
        assert "channel_binding" not in str(engine.url)
    finally:
        engine.dispose()


class _FakeConnection:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, statement):
        return None


class _FlakyEngine:
    def __init__(self, failures: int):
        self.failures = failures
        self.calls = 0

    def connect(self):
        self.calls += 1
        if self.calls <= self.failures:
            raise OperationalError("SELECT 1", {}, Exception("compute is suspended"))
        return _FakeConnection()


def test_wait_for_database_retries_on_first_connect():
    engine = _FlakyEngine(failures=2)
    sleeps: list[float] = []
    wait_for_database(engine, attempts=3, delay=0.25, sleep=sleeps.append)
    assert engine.calls == 3
    assert sleeps == [0.25, 0.25]

    failing = _FlakyEngine(failures=99)
    with pytest.raises(RuntimeError) as excinfo:
        wait_for_database(failing, attempts=2, delay=0, sleep=lambda _: None)
    assert "database is not reachable" in str(excinfo.value).lower()
    assert failing.calls == 2


def test_admin_warns_at_80_percent_and_upload_fails_at_storage_cap(client, account):
    headers = account["headers"]
    workspace = account["workspace_id"]
    db = SessionLocal()
    try:
        user = db.get(User, account["user"]["id"])
        user.is_staff = True
        db.commit()
    finally:
        db.close()

    project = client.post(
        f"/api/v1/workspaces/{workspace}/projects",
        json={"title": "Quota test"},
        headers=headers,
    )
    assert project.status_code == 201, project.text
    project_id = project.json()["id"]

    db = SessionLocal()
    try:
        asset = Asset(
            workspace_id=workspace,
            project_id=project_id,
            asset_type="source_video",
            source_type="upload",
            storage_key="workspaces/quota-test/source.mp4",
            original_filename="source.mp4",
            mime_type="video/mp4",
            file_size=820 * 1024 * 1024,
            processing_status="ready",
        )
        db.add(asset)
        db.commit()
        asset_id = asset.id
    finally:
        db.close()

    status = client.get("/api/v1/admin/status", headers=headers)
    assert status.status_code == 200, status.text
    storage = status.json()["storage"]
    assert storage["limit_mb"] == 1024
    assert storage["warning"] == "near_limit"
    assert storage["percent"] >= 80.0

    # A file that still fits is accepted at 80%.
    small = client.post(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}/uploads",
        json={"filename": "clip.mp4", "mime_type": "video/mp4", "size": 10 * 1024 * 1024, "rights_confirmed": True},
        headers=headers,
    )
    assert small.status_code == 201, small.text

    db = SessionLocal()
    try:
        asset = db.get(Asset, asset_id)
        asset.file_size = 1024 * 1024 * 1024
        db.commit()
    finally:
        db.close()

    status = client.get("/api/v1/admin/status", headers=headers)
    assert status.json()["storage"]["warning"] == "full"

    blocked = client.post(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}/uploads",
        json={"filename": "clip.mp4", "mime_type": "video/mp4", "size": 1024, "rights_confirmed": True},
        headers=headers,
    )
    assert blocked.status_code == 507, blocked.text
    error = blocked.json()["error"]
    assert error["code"] == "storage_full"
    assert "Storage is full" in error["message"]
    assert "Delete old projects" in error["message"]

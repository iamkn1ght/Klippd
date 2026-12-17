"""Rate limiter, monitoring, publish modes and provider registry tests."""

from __future__ import annotations

from datetime import timedelta

from app.db import SessionLocal, utcnow
from app.models import ProcessingJob, WorkerHeartbeat
from app.providers.social.base import Capabilities
from app.providers.social.registry import get_provider, provider_statuses
from app.ratelimit import Limit, SlidingWindowLimiter
from app.services.publishing import _resolve_mode


def test_sliding_window_blocks_after_limit():
    limiter = SlidingWindowLimiter()
    limit = Limit(3, 60)
    for clock in (0.0, 1.0, 2.0):
        allowed, _ = limiter.check("k", limit, now=clock)
        assert allowed
    allowed, retry_after = limiter.check("k", limit, now=3.0)
    assert allowed is False
    assert retry_after >= 1
    # The window moves: the first hit leaves after 60 seconds.
    allowed, _ = limiter.check("k", limit, now=61.0)
    assert allowed


def test_sliding_window_is_per_key():
    limiter = SlidingWindowLimiter()
    limit = Limit(1, 60)
    assert limiter.check("a", limit, now=0)[0]
    assert limiter.check("b", limit, now=0)[0]
    assert not limiter.check("a", limit, now=0)[0]


def test_limiter_reports_wait_time():
    limiter = SlidingWindowLimiter()
    limit = Limit(1, 30)
    limiter.check("x", limit, now=10)
    allowed, retry_after = limiter.check("x", limit, now=15)
    assert not allowed
    assert retry_after == 26


def test_disabled_limit_allows_everything():
    limiter = SlidingWindowLimiter()
    for _ in range(50):
        assert limiter.check("z", Limit(0, 60))[0]
        assert limiter.check("z", Limit(5, 0))[0]


def test_registry_lists_unconfigured_youtube_honestly():
    platforms = {item["key"]: item for item in provider_statuses()}
    assert "tiktok" in platforms
    assert "youtube" in platforms
    youtube = platforms["youtube"]
    assert youtube["configured"] is False
    assert "KLIPPD_YOUTUBE_CLIENT_ID" in (youtube["setup_message"] or "")
    assert youtube["capabilities"]["can_publish"] is False


def test_youtube_refuses_without_credentials():
    provider = get_provider("youtube")
    assert provider.is_configured is False
    try:
        provider.authorization_url(state="s", code_challenge="c", redirect_uri="r")
    except Exception as exc:  # ProviderNotConfigured
        assert getattr(exc, "code", "") == "provider_not_configured"
    else:  # pragma: no cover
        raise AssertionError("an unconfigured provider must refuse")


def test_publish_mode_defaults_and_rejects_unknown():
    capabilities = Capabilities(can_publish=True, publish_mode="direct", publish_modes=["direct", "upload_draft"])
    assert _resolve_mode(capabilities, None) == "direct"
    assert _resolve_mode(capabilities, "upload_draft") == "upload_draft"
    try:
        _resolve_mode(capabilities, "teleport")
    except Exception as exc:
        assert getattr(exc, "code", "") == "publish_mode_unsupported"
    else:  # pragma: no cover
        raise AssertionError("an unknown mode must be refused")


def test_system_status_reports_queue_and_worker(client, account):
    headers = account["headers"]
    db = SessionLocal()
    try:
        db.add(
            ProcessingJob(
                workspace_id=account["workspace_id"],
                job_type="probe_asset",
                status="pending",
                input_json="{}",
            )
        )
        db.add(
            WorkerHeartbeat(
                worker_name="test-worker",
                started_at=utcnow(),
                last_seen_at=utcnow(),
                processed_jobs=4,
            )
        )
        db.commit()
    finally:
        db.close()

    response = client.get(f"/api/v1/workspaces/{account['workspace_id']}/system/status", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["queue"]["pending"] == 1
    assert body["workers"]["active"] == 1
    assert body["storage_provider"] == "local"

    global_response = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/system/status/global", headers=headers
    )
    assert global_response.status_code == 200
    assert global_response.json()["status"] in {"ok", "degraded"}


def test_stale_worker_is_reported(client, account):
    db = SessionLocal()
    try:
        db.add(
            WorkerHeartbeat(
                worker_name="old-worker",
                started_at=utcnow() - timedelta(hours=1),
                last_seen_at=utcnow() - timedelta(hours=1),
                processed_jobs=1,
            )
        )
        db.commit()
    finally:
        db.close()
    body = client.get(
        f"/api/v1/workspaces/{account['workspace_id']}/system/status", headers=account["headers"]
    ).json()
    assert body["workers"]["active"] == 0
    assert body["workers"]["workers"][0]["stale"] is True


def test_ready_endpoint(client):
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["database"] == "ok"


def test_rate_limit_trusts_forwarded_header_only_from_caddy(monkeypatch):
    from starlette.requests import Request

    from app import ratelimit
    from app.config import get_settings

    def make_request(peer: str, forwarded: str | None = None) -> Request:
        headers = []
        if forwarded is not None:
            headers.append((b"x-forwarded-for", forwarded.encode("ascii")))
        return Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/v1/projects",
                "headers": headers,
                "client": (peer, 12345),
                "server": ("127.0.0.1", 8000),
                "scheme": "http",
                "query_string": b"",
            }
        )

    settings = get_settings()
    monkeypatch.setattr(settings, "trusted_proxies", "172.30.0.2/32")
    # From Caddy: use the client address Caddy appended.
    assert ratelimit.client_key(make_request("172.30.0.2", "198.51.100.7")) == "198.51.100.7"
    # A client-supplied fake address before Caddy's value is ignored.
    assert (
        ratelimit.client_key(make_request("172.30.0.2", "203.0.113.9, 198.51.100.7"))
        == "198.51.100.7"
    )
    # A direct peer that is not Caddy cannot set its own address.
    assert ratelimit.client_key(make_request("10.0.0.5", "198.51.100.7")) == "10.0.0.5"
    # No forwarded header: use the direct peer.
    assert ratelimit.client_key(make_request("172.30.0.2")) == "172.30.0.2"
    # Empty trusted list ignores the header.
    monkeypatch.setattr(settings, "trusted_proxies", "")
    assert ratelimit.client_key(make_request("172.30.0.2", "198.51.100.7")) == "172.30.0.2"

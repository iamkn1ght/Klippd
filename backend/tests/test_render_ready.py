"""Render free web service readiness: blueprint, production checks, wake state."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from app import ratelimit
from app.config import Settings

ROOT = Path(__file__).resolve().parents[2]


def _prod_settings(**overrides) -> Settings:
    values = {
        "app_env": "production",
        "secret_key": "prod-secret-key-0123456789-abcdefghijklmnopqrstuvwxyz",
        "database_url": "postgresql://klippd:pass@ep-example.neon.tech/klippd?sslmode=require",
        "storage_provider": "s3",
        "storage_bucket": "klippd-beta",
        "storage_region": "us-east-1",
        "storage_endpoint": "https://example.supabase.co/storage/v1/s3",
        "storage_access_key": "access",
        "storage_secret_key": "secret",
        "rate_limit_enabled": True,
        "fake_provider_enabled": False,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_production_starts_with_postgres_and_s3_settings():
    _prod_settings().validate_runtime()


def test_production_fails_with_clear_message_without_postgres_and_s3():
    with pytest.raises(RuntimeError) as excinfo:
        _prod_settings(database_url="sqlite:///./data/klippd.db").validate_runtime()
    assert "PostgreSQL" in str(excinfo.value)
    assert "KLIPPD_DATABASE_URL" in str(excinfo.value)

    with pytest.raises(RuntimeError) as excinfo:
        _prod_settings(storage_provider="local").validate_runtime()
    assert "S3" in str(excinfo.value)
    assert "KLIPPD_STORAGE_PROVIDER" in str(excinfo.value)

    with pytest.raises(RuntimeError) as excinfo:
        _prod_settings(storage_bucket="", storage_secret_key="").validate_runtime()
    message = str(excinfo.value)
    assert "KLIPPD_STORAGE_BUCKET" in message
    assert "KLIPPD_STORAGE_SECRET_KEY" in message
    assert "KLIPPD_STORAGE_ACCESS_KEY" not in message


def test_render_blueprint_is_a_free_web_service_on_port_and_ready_health():
    text = (ROOT / "render.yaml").read_text(encoding="utf-8")
    assert "type: web" in text
    assert "plan: free" in text
    assert "rootDir: backend" in text
    assert "healthCheckPath: /health/ready" in text
    assert "--port $PORT" in text
    assert "buildCommand: pip install" in text
    for secret_key in (
        "KLIPPD_SECRET_KEY",
        "KLIPPD_DATABASE_URL",
        "KLIPPD_STORAGE_ACCESS_KEY",
        "KLIPPD_STORAGE_SECRET_KEY",
        "KLIPPD_TRANSCRIPTION_API_KEY",
    ):
        block = text.split(f"key: {secret_key}", 1)[1].split("- key:", 1)[0]
        assert "sync: false" in block, secret_key
    assert "key: KLIPPD_TRANSCRIPTION_BASE_URL" in text
    assert "https://api.groq.com/openai/v1" in text
    assert "whisper-large-v3-turbo" in text
    assert "key: KLIPPD_TRUSTED_PROXIES" in text


def test_rate_limit_uses_render_forwarded_ip_only_from_the_render_proxy(monkeypatch):
    monkeypatch.setattr(
        ratelimit,
        "get_settings",
        lambda: SimpleNamespace(trusted_proxies="10.0.0.0/8"),
    )

    def request(peer: str, forwarded: str) -> Request:
        return Request(
            {
                "type": "http",
                "client": (peer, 50000),
                "headers": [(b"x-forwarded-for", forwarded.encode())],
            }
        )

    # Render's proxy is in the private network and appends the real client IP.
    assert ratelimit.client_key(request("10.0.0.12", "198.51.100.7, 203.0.113.9")) == "203.0.113.9"
    # A direct public peer cannot spoof X-Forwarded-For.
    assert ratelimit.client_key(request("203.0.113.50", "203.0.113.9")) == "203.0.113.50"


def test_web_app_shows_a_wake_notice_for_slow_api_requests():
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert 'id="wake-notice"' in index
    assert "Server is waking up" in index
    assert "function fetchWithWake" in app_js
    assert "WAKE_NOTICE_AFTER_MS" in app_js
    assert "fetchWithWake(target, init)" in app_js

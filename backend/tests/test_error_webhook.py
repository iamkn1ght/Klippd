"""Error webhook payloads for Slack, Discord and generic collectors."""

from __future__ import annotations

from types import SimpleNamespace

from app import error_tracking


def test_slack_webhook_gets_text_field(monkeypatch):
    calls = []

    def fake_post(url, json=None, timeout=None):
        calls.append((url, json))
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(error_tracking.httpx, "post", fake_post)
    monkeypatch.setattr(
        error_tracking,
        "get_settings",
        lambda: SimpleNamespace(
            error_webhook_url="https://hooks.slack.com/services/T000/B000/XXXX"
        ),
    )
    error_tracking.capture_exception(ValueError("boom"), where="POST /api/v1/test")
    assert len(calls) == 1
    _, body = calls[0]
    assert set(body) == {"text"}
    assert "ValueError" in body["text"]
    assert "POST /api/v1/test" in body["text"]
    assert "boom" in body["text"]


def test_discord_webhook_gets_content_field(monkeypatch):
    calls = []
    monkeypatch.setattr(
        error_tracking.httpx,
        "post",
        lambda url, json=None, timeout=None: calls.append((url, json))
        or SimpleNamespace(status_code=204),
    )
    monkeypatch.setattr(
        error_tracking,
        "get_settings",
        lambda: SimpleNamespace(
            error_webhook_url="https://discord.com/api/webhooks/123456/abcdef"
        ),
    )
    error_tracking.capture_exception(RuntimeError("bad job"), where="job:render_clip", context={"job_id": "j1"})
    _, body = calls[0]
    assert set(body) == {"content"}
    assert "RuntimeError" in body["content"]
    assert "job:render_clip" in body["content"]
    assert '"job_id": "j1"' in body["content"]


def test_generic_webhook_gets_raw_payload(monkeypatch):
    body = error_tracking.build_webhook_body(
        "https://example.test/hook",
        {"where": "unit", "error": "ValueError", "message": "boom", "request_id": None, "context": {}},
    )
    assert body["error"] == "ValueError"
    assert body["where"] == "unit"


def test_slack_and_discord_https_variants_are_recognized():
    payload = {"where": "w", "error": "E", "message": "m", "request_id": None, "context": {}}
    assert "text" in error_tracking.build_webhook_body("https://hooks.slack.com/services/a/b/c", payload)
    assert "content" in error_tracking.build_webhook_body(
        "https://discordapp.com/api/webhooks/1/2", payload
    )
    assert "content" in error_tracking.build_webhook_body(
        "https://canary.discord.com/api/webhooks/1/2", payload
    )


def test_failed_webhook_does_not_raise(monkeypatch):
    monkeypatch.setattr(
        error_tracking.httpx,
        "post",
        lambda url, json=None, timeout=None: SimpleNamespace(status_code=400),
    )
    monkeypatch.setattr(
        error_tracking,
        "get_settings",
        lambda: SimpleNamespace(error_webhook_url="https://hooks.slack.com/services/a/b/c"),
    )
    error_tracking.capture_exception(ValueError("boom"), where="unit")  # must not raise

    def explode(url, json=None, timeout=None):
        raise error_tracking.httpx.ConnectError("down")

    monkeypatch.setattr(error_tracking.httpx, "post", explode)
    error_tracking.capture_exception(ValueError("boom"), where="unit")  # must not raise

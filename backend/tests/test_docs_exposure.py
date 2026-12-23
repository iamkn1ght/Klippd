"""API docs exposure: off by default in production, on in dev and test."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import create_app


def _client_with(monkeypatch, **env: str) -> TestClient:
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    try:
        return TestClient(create_app())
    finally:
        get_settings.cache_clear()


def test_docs_are_off_in_production_by_default(monkeypatch):
    client = _client_with(monkeypatch, KLIPPD_APP_ENV="production")
    assert client.get("/api/docs").status_code == 404
    assert client.get("/api/openapi.json").status_code == 404


def test_docs_can_be_turned_on_in_production(monkeypatch):
    client = _client_with(
        monkeypatch, KLIPPD_APP_ENV="production", KLIPPD_API_DOCS_ENABLED="true"
    )
    assert client.get("/api/docs").status_code == 200
    assert client.get("/api/openapi.json").status_code == 200


def test_docs_are_on_in_development_and_test(monkeypatch):
    client = _client_with(monkeypatch, KLIPPD_APP_ENV="development")
    assert client.get("/api/docs").status_code == 200
    assert client.get("/api/openapi.json").status_code == 200
    client = _client_with(monkeypatch, KLIPPD_APP_ENV="test")
    assert client.get("/api/docs").status_code == 200


def test_docs_can_be_turned_off_in_development(monkeypatch):
    client = _client_with(
        monkeypatch, KLIPPD_APP_ENV="development", KLIPPD_API_DOCS_ENABLED="false"
    )
    assert client.get("/api/docs").status_code == 404
    assert client.get("/api/openapi.json").status_code == 404

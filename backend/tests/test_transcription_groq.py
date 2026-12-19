"""Groq/OpenAI-compatible transcription: configurable base URL, model, segments and 429 retry."""

from __future__ import annotations

import json

import httpx
import pytest

from app.config import Settings
from app.providers import transcription
from app.providers.transcription import OpenAITranscriber, TranscriptionError, get_transcription_provider


class FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None, headers: dict | None = None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = httpx.Headers(headers or {})

    def json(self):
        return self._payload


def _settings(**overrides) -> Settings:
    values = {
        "secret_key": "test-secret-key-0123456789-abcdefghijklmnop",
        "transcription_provider": "openai",
        "transcription_api_key": "test-key",
        "transcription_model": "whisper-large-v3-turbo",
        "transcription_base_url": "https://api.groq.com/openai/v1",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_base_url_and_model_are_configurable_and_default_to_openai():
    default = Settings(_env_file=None, secret_key="test-secret-key-0123456789-abcdefghijklmnop")
    assert default.transcription_base_url == "https://api.openai.com/v1"
    provider = get_transcription_provider(_settings())
    assert isinstance(provider, OpenAITranscriber)
    assert provider.endpoint == "https://api.groq.com/openai/v1/audio/transcriptions"
    assert provider.model == "whisper-large-v3-turbo"


def test_groq_verbose_json_gives_segment_timestamps(tmp_path, monkeypatch):
    audio = tmp_path / "chunk-000.mp3"
    audio.write_bytes(b"fake-mp3")
    calls = []

    def fake_post(url, **kwargs):
        calls.append({"url": url, **kwargs})
        return FakeResponse(
            200,
            {
                "task": "transcribe",
                "language": "english",
                "duration": 3.25,
                "text": " Hello there. General Kenobi. ",
                "segments": [
                    {"id": 0, "start": 0.0, "end": 1.2, "text": " Hello there. "},
                    {"id": 1, "start": 1.25, "end": 3.25, "text": " General Kenobi. "},
                    {"id": 2, "start": 3.25, "end": 3.25, "text": ""},
                ],
            },
            headers={"content-type": "application/json"},
        )

    monkeypatch.setattr(transcription.httpx, "post", fake_post)
    provider = OpenAITranscriber(
        "test-key", "whisper-large-v3-turbo", "https://api.groq.com/openai/v1"
    )
    result = provider.transcribe(audio)

    assert len(calls) == 1
    assert calls[0]["url"] == "https://api.groq.com/openai/v1/audio/transcriptions"
    assert calls[0]["data"]["model"] == "whisper-large-v3-turbo"
    assert calls[0]["data"]["response_format"] == "verbose_json"
    assert calls[0]["data"]["timestamp_granularities[]"] == "segment"
    assert result.language == "english"
    assert result.segments == [
        {"start_ms": 0, "end_ms": 1200, "text": "Hello there."},
        {"start_ms": 1250, "end_ms": 3250, "text": "General Kenobi."},
    ]


def test_429_waits_for_retry_after_then_succeeds(tmp_path, monkeypatch):
    audio = tmp_path / "chunk-000.mp3"
    audio.write_bytes(b"fake-mp3")
    responses = [
        FakeResponse(429, {"error": {"message": "rate limit"}}, headers={"Retry-After": "2"}),
        FakeResponse(429, {"error": {"message": "rate limit"}}, headers={"Retry-After": "0.5"}),
        FakeResponse(
            200,
            {
                "language": "en",
                "segments": [{"start": 0.0, "end": 1.5, "text": "After wait."}],
            },
        ),
    ]
    calls = []

    def fake_post(url, **kwargs):
        calls.append(url)
        return responses.pop(0)

    sleeps = []
    monkeypatch.setattr(transcription.httpx, "post", fake_post)
    provider = OpenAITranscriber(
        "test-key",
        "whisper-large-v3-turbo",
        "https://api.groq.com/openai/v1",
        max_retries=3,
        sleep=sleeps.append,
    )
    result = provider.transcribe(audio)
    assert len(calls) == 3
    assert sleeps == [2.0, 0.5]
    assert result.segments == [{"start_ms": 0, "end_ms": 1500, "text": "After wait."}]


def test_429_stops_after_max_retries(tmp_path, monkeypatch):
    audio = tmp_path / "chunk-000.mp3"
    audio.write_bytes(b"fake-mp3")

    def fake_post(url, **kwargs):
        return FakeResponse(429, {"error": {"message": "rate limit"}}, headers={"Retry-After": "0"})

    sleeps = []
    monkeypatch.setattr(transcription.httpx, "post", fake_post)
    provider = OpenAITranscriber(
        "test-key",
        "whisper-large-v3-turbo",
        "https://api.groq.com/openai/v1",
        max_retries=2,
        sleep=sleeps.append,
    )
    with pytest.raises(TranscriptionError) as excinfo:
        provider.transcribe(audio)
    assert excinfo.value.code == "transcription_rate_limited"
    assert excinfo.value.retryable is True
    assert len(sleeps) == 2


def test_groq_payload_is_sent_as_multipart_with_auth_header(tmp_path, monkeypatch):
    audio = tmp_path / "chunk-000.mp3"
    audio.write_bytes(b"fake-mp3")
    seen = {}

    def fake_post(url, **kwargs):
        seen.update(kwargs)
        return FakeResponse(200, {"segments": [], "language": "en"})

    monkeypatch.setattr(transcription.httpx, "post", fake_post)
    provider = OpenAITranscriber("test-key", "whisper-large-v3-turbo", "https://api.groq.com/openai/v1")
    result = provider.transcribe(audio)
    assert seen["headers"] == {"Authorization": "Bearer test-key"}
    assert seen["files"]["file"][0] == "chunk-000.mp3"
    assert result.segments == []
    assert result.note == "The provider returned no speech segments."
    assert json.dumps(result.segments) == "[]"

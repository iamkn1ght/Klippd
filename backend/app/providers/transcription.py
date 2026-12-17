"""Speech-to-text providers.

If no provider is configured the adapter raises ``ProviderNotConfigured`` and
the step fails with a clear code. It never invents transcript text.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import httpx

from ..config import Settings


class TranscriptionError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class ProviderNotConfigured(TranscriptionError):
    def __init__(self, message: str) -> None:
        super().__init__("provider_not_configured", message, retryable=False)


@dataclass
class TranscriptionResult:
    segments: list[dict] = field(default_factory=list)
    language: str | None = None
    provider: str = ""
    note: str | None = None


class TranscriptionProvider(Protocol):
    name: str

    def transcribe(self, audio_path: Path) -> TranscriptionResult: ...


class StubTranscriber:
    """Explicit placeholder. Refuses to produce a transcript."""

    name = "stub"

    def transcribe(self, audio_path: Path) -> TranscriptionResult:
        raise ProviderNotConfigured(
            "No transcription provider is configured. Set KLIPPD_TRANSCRIPTION_PROVIDER=openai "
            "and KLIPPD_TRANSCRIPTION_API_KEY."
        )


class OpenAITranscriber:
    """OpenAI audio transcription with segment timestamps."""

    name = "openai-whisper"
    endpoint = "https://api.openai.com/v1/audio/transcriptions"

    def __init__(self, api_key: str, model: str = "whisper-1") -> None:
        self.api_key = api_key
        self.model = model

    def transcribe(self, audio_path: Path) -> TranscriptionResult:
        if not audio_path.is_file():
            raise TranscriptionError("audio_missing", "The extracted audio file is missing.")
        try:
            with open(audio_path, "rb") as handle:
                response = httpx.post(
                    self.endpoint,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    data={
                        "model": self.model,
                        "response_format": "verbose_json",
                        "timestamp_granularities[]": "segment",
                    },
                    files={"file": (audio_path.name, handle, "audio/wav")},
                    timeout=1800,
                )
        except httpx.HTTPError as exc:
            raise TranscriptionError("transcription_network", "The transcription service could not be reached.", retryable=True) from exc

        if response.status_code == 401:
            raise TranscriptionError("transcription_unauthorized", "The transcription API key was rejected.")
        if response.status_code == 429:
            raise TranscriptionError("transcription_rate_limited", "The transcription service is rate limited.", retryable=True)
        if response.status_code >= 500:
            raise TranscriptionError("transcription_unavailable", "The transcription service is unavailable.", retryable=True)
        if response.status_code >= 400:
            raise TranscriptionError("transcription_rejected", "The transcription service rejected the audio file.")

        try:
            payload = response.json()
        except ValueError as exc:
            raise TranscriptionError("transcription_bad_response", "The transcription response was not valid JSON.") from exc

        segments = []
        for item in payload.get("segments") or []:
            text = (item.get("text") or "").strip()
            if not text:
                continue
            segments.append(
                {
                    "start_ms": int(float(item.get("start", 0)) * 1000),
                    "end_ms": int(float(item.get("end", 0)) * 1000),
                    "text": text,
                }
            )
        return TranscriptionResult(
            segments=segments,
            language=payload.get("language"),
            provider=self.name,
            note=None if segments else "The provider returned no speech segments.",
        )


_override: TranscriptionProvider | None = None


def set_transcription_provider(provider: TranscriptionProvider | None) -> None:
    """Test hook. Production code uses ``get_transcription_provider``."""
    global _override
    _override = provider


def get_transcription_provider(settings: Settings) -> TranscriptionProvider:
    if _override is not None:
        return _override
    provider = settings.transcription_provider.lower()
    if provider == "openai":
        if not settings.transcription_api_key:
            raise ProviderNotConfigured(
                "KLIPPD_TRANSCRIPTION_API_KEY is empty. Add a key to enable transcription."
            )
        return OpenAITranscriber(settings.transcription_api_key, settings.transcription_model)
    return StubTranscriber()

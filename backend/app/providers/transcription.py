"""Speech-to-text providers.

If no provider is configured the adapter raises ``ProviderNotConfigured`` and
the step fails with a clear code. It never invents transcript text.
"""

from __future__ import annotations

import mimetypes
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import httpx

from ..config import Settings
from ..media import (
    AUDIO_CHUNK_SECONDS,
    MAX_TRANSCRIPTION_CHUNK_BYTES,
    probe_audio_ms,
    split_audio_chunks,
)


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


DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
MAX_RETRY_AFTER_SECONDS = 60.0


def _retry_after_seconds(response: httpx.Response, attempt: int) -> float:
    """Wait time from Retry-After, or a small backoff when the header is absent."""
    raw = (response.headers.get("retry-after") or "").strip()
    if raw:
        try:
            return max(0.0, min(float(raw), MAX_RETRY_AFTER_SECONDS))
        except ValueError:
            pass
    return float(min(2 ** attempt, 30))


class OpenAITranscriber:
    """Whisper-compatible audio transcription with segment timestamps.

    The base URL is configurable so the same adapter works with OpenAI and
    Groq (``https://api.groq.com/openai/v1`` with ``whisper-large-v3-turbo``).
    Both return ``verbose_json`` segments with start and end times.
    """

    name = "openai-whisper"

    def __init__(
        self,
        api_key: str,
        model: str = "whisper-1",
        base_url: str = DEFAULT_OPENAI_BASE_URL,
        *,
        max_retries: int = 3,
        sleep=time.sleep,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.endpoint = f"{base_url.rstrip('/')}/audio/transcriptions"
        self.max_retries = max_retries
        self.sleep = sleep

    def transcribe(self, audio_path: Path) -> TranscriptionResult:
        if not audio_path.is_file():
            raise TranscriptionError("audio_missing", "The extracted audio file is missing.")
        response: httpx.Response | None = None
        for attempt in range(self.max_retries + 1):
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
                        files={
                            "file": (
                                audio_path.name,
                                handle,
                                mimetypes.guess_type(audio_path.name)[0] or "audio/mpeg",
                            )
                        },
                        timeout=1800,
                    )
            except httpx.HTTPError as exc:
                raise TranscriptionError("transcription_network", "The transcription service could not be reached.", retryable=True) from exc
            if response.status_code == 429:
                if attempt < self.max_retries:
                    self.sleep(_retry_after_seconds(response, attempt))
                    continue
                raise TranscriptionError("transcription_rate_limited", "The transcription service is rate limited. Try again shortly.", retryable=True)
            break
        assert response is not None

        if response.status_code == 401:
            raise TranscriptionError("transcription_unauthorized", "The transcription API key was rejected.")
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
            start_ms = int(round(float(item.get("start", 0)) * 1000))
            end_ms = int(round(float(item.get("end", 0)) * 1000))
            if end_ms <= start_ms:
                continue
            segments.append(
                {
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                    "text": text,
                }
            )
        return TranscriptionResult(
            segments=segments,
            language=payload.get("language"),
            provider=self.name,
            note=None if segments else "The provider returned no speech segments.",
        )


def transcribe_audio(
    provider: TranscriptionProvider,
    audio_path: Path,
    work_dir: Path,
    *,
    chunk_seconds: int = AUDIO_CHUNK_SECONDS,
) -> TranscriptionResult:
    """Split audio into compressed chunks, transcribe each, offset and merge.

    Whisper rejects files over 25 MB. A long recording is cut into short MP3
    chunks, so the request stays small and every segment keeps its real time.
    """
    chunks = split_audio_chunks(audio_path, work_dir, chunk_seconds=chunk_seconds)
    segments: list[dict] = []
    language: str | None = None
    provider_name = ""
    offset_ms = 0
    missing_note: str | None = None
    for chunk in chunks:
        if chunk.stat().st_size >= MAX_TRANSCRIPTION_CHUNK_BYTES:
            raise TranscriptionError("audio_chunk_too_large", "An audio chunk is larger than 25 MB.")
        result = provider.transcribe(chunk)
        provider_name = result.provider or provider_name
        if language is None and result.language:
            language = result.language
        if not result.segments and missing_note is None and result.note:
            missing_note = result.note
        for segment in result.segments:
            text = str(segment.get("text") or "").strip()
            if not text:
                continue
            start_ms = int(segment["start_ms"]) + offset_ms
            end_ms = int(segment["end_ms"]) + offset_ms
            if end_ms <= start_ms:
                continue
            segments.append({"start_ms": start_ms, "end_ms": end_ms, "text": text})
        offset_ms += probe_audio_ms(chunk)
    segments.sort(key=lambda item: item["start_ms"])
    note = None if segments else (missing_note or "The provider returned no speech segments.")
    return TranscriptionResult(
        segments=segments,
        language=language,
        provider=provider_name,
        note=note,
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
    if provider in {"openai", "groq"}:
        if not settings.transcription_api_key:
            raise ProviderNotConfigured(
                "KLIPPD_TRANSCRIPTION_API_KEY is empty. Add a key to enable transcription."
            )
        return OpenAITranscriber(
            settings.transcription_api_key,
            settings.transcription_model,
            settings.transcription_base_url,
        )
    return StubTranscriber()

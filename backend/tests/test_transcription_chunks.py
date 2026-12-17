"""Long audio transcription: compressed chunks under 25 MB with offset times."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.media import MAX_TRANSCRIPTION_CHUNK_BYTES, probe_audio_ms, split_audio_chunks
from app.providers.transcription import TranscriptionResult, transcribe_audio


class FakeChunkProvider:
    name = "fake-chunks"

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def transcribe(self, audio_path: Path) -> TranscriptionResult:
        self.calls.append((audio_path.name, audio_path.stat().st_size))
        index = len(self.calls)
        return TranscriptionResult(
            segments=[{"start_ms": 0, "end_ms": 2000, "text": f"chunk {index} line"}],
            language="en",
            provider=self.name,
        )


@pytest.fixture(scope="module")
def ninety_minute_audio(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("long-audio") / "ninety.wav"
    command = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
        "-t", "5400", "-c:a", "pcm_s16le", str(path),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        pytest.skip(f"FFmpeg is not available: {result.stderr[-200:]}")
    return path


def test_90_minute_audio_is_split_under_25_mb_and_timestamps_are_offset(ninety_minute_audio, tmp_path):
    provider = FakeChunkProvider()
    chunks_dir = tmp_path / "chunks"
    result = transcribe_audio(provider, ninety_minute_audio, chunks_dir)

    chunks = sorted(chunks_dir.glob("chunk-*.mp3"))
    # 5400 seconds / 900 second chunks. MP3 frame padding can add a short tail chunk.
    assert len(chunks) >= 6
    assert len(provider.calls) == len(chunks)
    for name, size in provider.calls:
        assert name.startswith("chunk-") and name.endswith(".mp3")
        assert size < MAX_TRANSCRIPTION_CHUNK_BYTES
        assert size < 25 * 1024 * 1024

    durations = [probe_audio_ms(chunk) for chunk in chunks]
    assert abs(sum(durations) - 5_400_000) < 5_000

    assert result.provider == "fake-chunks"
    assert result.language == "en"
    assert len(result.segments) == len(chunks)
    assert [segment["text"] for segment in result.segments] == [
        f"chunk {index} line" for index in range(1, len(chunks) + 1)
    ]
    offset = 0
    for index, segment in enumerate(result.segments):
        assert segment["start_ms"] == offset
        assert segment["end_ms"] == offset + 2000
        offset += durations[index]
    assert result.segments[-1]["start_ms"] > 5_400_000 - 1_000_000

    # The split function itself enforces the 25 MB limit and returns sorted chunks.
    again = split_audio_chunks(ninety_minute_audio, tmp_path / "again")
    assert [chunk.name for chunk in again] == [
        f"chunk-{index:03d}.mp3" for index in range(len(again))
    ]
    assert all(chunk.stat().st_size < 25 * 1024 * 1024 for chunk in again)

"""FFmpeg and ffprobe helpers.

Long media work always runs in a worker. Missing tools raise a clear error
instead of producing a silently broken clip.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import get_settings
from .constants import OVERLAY_POSITIONS


class MediaError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class MediaInfo:
    duration_ms: int
    width: int
    height: int
    frame_rate: float | None
    video_codec: str | None
    audio_codec: str | None
    has_audio: bool


def _tool_path(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise MediaError("media_tool_missing", f"{name} is not installed on this server.")
    return found


def _run(args: list[str], timeout: int = 3600) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise MediaError("media_timeout", "The media command took too long.") from exc


def probe(path: Path) -> MediaInfo:
    settings = get_settings()
    ffprobe = _tool_path(settings.ffprobe_bin)
    if not path.is_file():
        raise MediaError("media_missing_file", "The media file is missing.")
    result = _run([ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], timeout=120)
    if result.returncode != 0:
        raise MediaError("media_probe_failed", "The file is not a readable media file.")
    try:
        payload = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaError("media_probe_failed", "The probe output could not be read.") from exc

    streams = payload.get("streams", []) or []
    format_info = payload.get("format", {}) or {}
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None:
        raise MediaError("media_no_video", "The file has no video stream.")

    duration = format_info.get("duration")
    if duration is None:
        duration = video.get("duration")
    try:
        duration_ms = int(float(duration) * 1000)
    except (TypeError, ValueError):
        raise MediaError("media_no_duration", "The file duration could not be read.") from None
    if duration_ms <= 0:
        raise MediaError("media_no_duration", "The file duration is not valid.")

    rate = video.get("avg_frame_rate") or video.get("r_frame_rate")
    frame_rate: float | None = None
    if rate and rate not in {"0/0"}:
        try:
            numerator, denominator = rate.split("/")
            frame_rate = round(float(numerator) / float(denominator), 3)
        except (ValueError, ZeroDivisionError):
            frame_rate = None

    return MediaInfo(
        duration_ms=duration_ms,
        width=int(video.get("width") or 0),
        height=int(video.get("height") or 0),
        frame_rate=frame_rate,
        video_codec=video.get("codec_name"),
        audio_codec=audio.get("codec_name") if audio else None,
        has_audio=audio is not None,
    )


def make_proxy(source: Path, destination: Path, max_height: int = 720) -> bool:
    """Make a smaller working copy for analysis. The final render uses the original."""
    settings = get_settings()
    ffmpeg = _tool_path(settings.ffmpeg_bin)
    destination.parent.mkdir(parents=True, exist_ok=True)
    result = _run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(source),
            "-vf", f"scale=-2:'min({max_height},ih)'",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
            "-c:a", "aac", "-b:a", "96k",
            "-movflags", "+faststart",
            str(destination),
        ]
    )
    if result.returncode != 0 or not destination.is_file() or destination.stat().st_size == 0:
        destination.unlink(missing_ok=True)
        raise MediaError("proxy_failed", "The smaller analysis copy could not be made.")
    return True


def extract_audio(source: Path, destination: Path) -> None:
    settings = get_settings()
    ffmpeg = _tool_path(settings.ffmpeg_bin)
    destination.parent.mkdir(parents=True, exist_ok=True)
    result = _run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(source),
            "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
            str(destination),
        ]
    )
    if result.returncode != 0 or not destination.is_file():
        raise MediaError("audio_extract_failed", "The audio track could not be extracted.")
    if destination.stat().st_size == 0:
        raise MediaError("audio_extract_failed", "The audio track is empty.")


AUDIO_CHUNK_SECONDS = 900
MAX_TRANSCRIPTION_CHUNK_BYTES = 25 * 1024 * 1024


def probe_audio_ms(path: Path) -> int:
    """Read the duration of an audio file in milliseconds."""
    settings = get_settings()
    ffprobe = _tool_path(settings.ffprobe_bin)
    if not path.is_file():
        raise MediaError("media_missing_file", "The audio file is missing.")
    result = _run(
        [
            ffprobe, "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(path),
        ],
        timeout=120,
    )
    try:
        return int(float((result.stdout or "").strip()) * 1000)
    except ValueError as exc:
        raise MediaError("media_no_duration", "The audio duration could not be read.") from exc


def split_audio_chunks(
    source: Path, out_dir: Path, *, chunk_seconds: int = AUDIO_CHUNK_SECONDS
) -> list[Path]:
    """Convert audio to small mono MP3 chunks for speech-to-text.

    A 15-minute chunk at 32 kbps is about 3.6 MB, well under the 25 MB limit.
    Each chunk starts at zero; the caller adds the offset for each chunk.
    """
    settings = get_settings()
    ffmpeg = _tool_path(settings.ffmpeg_bin)
    if not source.is_file():
        raise MediaError("audio_missing", "The extracted audio file is missing.")
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = out_dir / "chunk-%03d.mp3"
    result = _run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(source),
            "-vn", "-ac", "1", "-ar", "16000",
            "-c:a", "libmp3lame", "-b:a", "32k",
            "-f", "segment", "-segment_time", str(int(chunk_seconds)),
            "-reset_timestamps", "1",
            str(pattern),
        ]
    )
    chunks = sorted(out_dir.glob("chunk-*.mp3"))
    if result.returncode != 0 or not chunks:
        detail = (result.stderr or "").strip().splitlines()
        message = detail[-1] if detail else "unknown error"
        raise MediaError("audio_split_failed", f"The audio could not be split for transcription: {message}")
    for chunk in chunks:
        if chunk.stat().st_size >= MAX_TRANSCRIPTION_CHUNK_BYTES:
            raise MediaError("audio_chunk_too_large", "An audio chunk is larger than 25 MB.")
    return chunks


@dataclass
class RenderSpec:
    source: Path
    destination: Path
    start_ms: int
    end_ms: int
    width: int
    height: int
    subtitle_path: Path | None = None
    crop_x: int | None = None
    overlay_path: Path | None = None
    overlay_position: str = "bottom-right"
    overlay_width: int | None = None


def _escape_subtitle_path(path: Path) -> str:
    text = str(path).replace("\\", "/")
    return text.replace(":", "\\:").replace("'", "\\'")


def build_video_filter(spec: RenderSpec, burn_captions: bool) -> str:
    filters = [
        f"crop=ih*{spec.width}/{spec.height}:ih" if spec.crop_x is None else f"crop=ih*{spec.width}/{spec.height}:ih:{spec.crop_x}:0",
        f"scale={spec.width}:{spec.height}:force_original_aspect_ratio=increase",
        f"crop={spec.width}:{spec.height}",
    ]
    if burn_captions and spec.subtitle_path is not None:
        filters.append(f"subtitles='{_escape_subtitle_path(spec.subtitle_path)}'")
    return ",".join(filters)


def _overlay_filter(spec: RenderSpec) -> str:
    x, y = OVERLAY_POSITIONS.get(spec.overlay_position, OVERLAY_POSITIONS["bottom-right"])
    width = spec.overlay_width or max(64, int(spec.width * 0.22))
    base = build_video_filter(spec, True)
    return f"[0:v]{base}[base];[1:v]scale={width}:-1[ov];[base][ov]overlay={x}:{y}[outv]"


def render_clip(spec: RenderSpec, *, burn_captions: bool = True) -> bool:
    """Render one clip. Returns True when captions were burned in.

    If the subtitle filter is not available in this FFmpeg build, the clip is
    rendered without captions and the caller records that fact. An overlay
    (logo or mark) is drawn on top in the chosen corner.
    """
    settings = get_settings()
    ffmpeg = _tool_path(settings.ffmpeg_bin)
    spec.destination.parent.mkdir(parents=True, exist_ok=True)
    duration_seconds = max(0.1, (spec.end_ms - spec.start_ms) / 1000.0)
    has_overlay = spec.overlay_path is not None and spec.overlay_path.is_file()

    def _attempt(with_captions: bool) -> subprocess.CompletedProcess:
        args = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{spec.start_ms / 1000.0:.3f}",
            "-t", f"{duration_seconds:.3f}",
            "-i", str(spec.source),
        ]
        if has_overlay:
            args += ["-stream_loop", "-1", "-i", str(spec.overlay_path)]
            if with_captions:
                filters = _overlay_filter(spec)
            else:
                base = build_video_filter(spec, False)
                x, y = OVERLAY_POSITIONS.get(spec.overlay_position, OVERLAY_POSITIONS["bottom-right"])
                width = spec.overlay_width or max(64, int(spec.width * 0.22))
                filters = (
                    f"[0:v]{base}[base];[1:v]scale={width}:-1[ov];"
                    f"[base][ov]overlay={x}:{y}[outv]"
                )
            args += ["-filter_complex", filters, "-map", "[outv]", "-map", "0:a?"]
        else:
            args += ["-vf", build_video_filter(spec, with_captions)]
        args += [
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart",
            str(spec.destination),
        ]
        return _run(args)

    if burn_captions and spec.subtitle_path is not None:
        result = _attempt(True)
        if result.returncode == 0 and spec.destination.is_file():
            return True

    result = _attempt(False)
    if result.returncode != 0 or not spec.destination.is_file():
        message = (result.stderr or "").strip().splitlines()
        detail = message[-1] if message else "unknown error"
        raise MediaError("render_failed", f"The clip could not be rendered: {detail}")
    return False


def validate_render(path: Path, expected_duration_ms: int, width: int, height: int) -> MediaInfo:
    if not path.is_file():
        raise MediaError("render_missing_output", "The rendered file is missing.")
    if path.stat().st_size == 0:
        raise MediaError("render_empty_output", "The rendered file is empty.")
    info = probe(path)
    tolerance = max(1500, int(expected_duration_ms * 0.12))
    if abs(info.duration_ms - expected_duration_ms) > tolerance:
        raise MediaError("render_bad_duration", "The rendered duration does not match the clip.")
    if info.width != width or info.height != height:
        raise MediaError("render_bad_resolution", "The rendered resolution does not match the target.")
    return info


def write_srt(segments: list[dict], clip_start_ms: int, destination: Path) -> None:
    """Write an SRT file with times relative to the clip start."""
    destination.parent.mkdir(parents=True, exist_ok=True)

    def stamp(value_ms: int) -> str:
        value_ms = max(0, value_ms)
        hours, remainder = divmod(value_ms, 3_600_000)
        minutes, remainder = divmod(remainder, 60_000)
        seconds, millis = divmod(remainder, 1000)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"

    lines: list[str] = []
    index = 1
    for segment in segments:
        start = int(segment["start_ms"]) - clip_start_ms
        end = int(segment["end_ms"]) - clip_start_ms
        if end <= 0:
            continue
        text = str(segment["text"]).strip()
        if not text:
            continue
        lines.append(str(index))
        lines.append(f"{stamp(start)} --> {stamp(end)}")
        lines.append(text)
        lines.append("")
        index += 1
    destination.write_text("\n".join(lines), encoding="utf-8")

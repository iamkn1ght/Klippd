"""Import a video from a direct URL, or read a YouTube link.

Safety rules:
* only http and https;
* the host must resolve to a public address (no loopback, private, link-local
  or reserved ranges);
* redirects are followed by hand, with the same check on every hop;
* content type must be video and the size must fit the upload limit.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import httpx

from ..config import get_settings
from ..constants import ASSET_READY, ASSET_UPLOADED
from ..db import utcnow
from ..errors import ApiError, JobFailure
from ..jobs import enqueue
from ..models import Asset, Project
from ..storage import get_storage

ALLOWED_SCHEMES = {"http", "https"}
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtu.be"}
TIMEOUT = httpx.Timeout(30.0, connect=10.0)


class ImportError_(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _is_public_address(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return ip.is_global and not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_public_url(url: str) -> httpx.URL:
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise ImportError_("unsupported_url", "Use an http or https link.")
    if not parsed.hostname:
        raise ImportError_("unsupported_url", "The link has no host.")
    if parsed.username or parsed.password:
        raise ImportError_("unsupported_url", "Links with a user name or password are not allowed.")
    host = parsed.hostname
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise ImportError_("host_not_found", "The link host could not be found.") from exc
    addresses = {info[4][0] for info in infos}
    if not addresses:
        raise ImportError_("host_not_found", "The link host did not resolve.")
    for address in addresses:
        if not _is_public_address(address):
            raise ImportError_(
                "private_address",
                "The link points to a private or internal address. That is not allowed.",
            )
    return httpx.URL(url.strip())


def _open_public(url: str) -> tuple[httpx.Client, httpx.Response]:
    """Open a stream, checking every redirect hop."""
    client = httpx.Client(timeout=TIMEOUT, follow_redirects=False)
    # validate_public_url returns an httpx.URL. Use it directly; httpx.URL has no .url.
    current = validate_public_url(url)
    for _ in range(5):
        try:
            request = client.build_request("GET", current)
            response = client.send(request, stream=True)
        except httpx.HTTPError as exc:
            client.close()
            raise ImportError_("download_failed", "The link could not be reached.") from exc
        if response.status_code in {301, 302, 303, 307, 308}:
            location = response.headers.get("location")
            response.close()
            if not location:
                client.close()
                raise ImportError_("download_failed", "The link redirected without a target.")
            current = validate_public_url(str(current.join(location)))
            continue
        if response.status_code >= 400:
            code = response.status_code
            response.close()
            client.close()
            raise ImportError_("download_failed", f"The link answered with HTTP {code}.")
        return client, response
    client.close()
    raise ImportError_("too_many_redirects", "The link redirected too many times.")


def import_url_to_asset(db, job) -> dict:
    """Worker handler: download a direct URL and enqueue the normal probe."""
    from ..jobs import job_payload

    payload = job_payload(job)
    project = db.get(Project, payload.get("project_id") or job.project_id)
    if project is None:
        raise JobFailure("project_missing", "The project no longer exists.")
    url = payload.get("url")
    if not url:
        raise JobFailure("bad_import", "The import has no URL.")
    settings = get_settings()
    max_bytes = settings.max_upload_mb * 1024 * 1024

    try:
        client, response = _open_public(url)
    except ImportError_ as exc:
        _fail_import(db, project, exc.code, exc.message)
        raise JobFailure(exc.code, exc.message) from exc
    except Exception as exc:
        message = "The import failed before it could start. Try again, or upload the file."
        _fail_import(db, project, "import_failed", message)
        raise JobFailure("import_failed", message) from exc

    try:
        content_type = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
        if content_type and not content_type.startswith("video/"):
            message = f"The link returned '{content_type or 'no type'}', not a video."
            _fail_import(db, project, "not_a_video", message)
            raise JobFailure("not_a_video", message)
        try:
            declared = int(response.headers.get("content-length") or 0)
        except ValueError:
            declared = 0
        if declared and declared > max_bytes:
            message = f"The video is larger than the {settings.max_upload_mb} MB limit."
            _fail_import(db, project, "file_too_large", message)
            raise JobFailure("file_too_large", message)

        suffix = Path(urlparse(url).path).suffix or ".mp4"
        if len(suffix) > 6 or not suffix[1:].isalnum():
            suffix = ".mp4"
        storage_key = (
            f"workspaces/{project.workspace_id}/projects/{project.id}/source/"
            f"import{utcnow().timestamp():.0f}{suffix}"
        )
        written = 0
        with tempfile.TemporaryDirectory(dir=get_settings().work_path) as temp_dir:
            target = Path(temp_dir) / f"import{suffix}"
            with open(target, "wb") as handle:
                for chunk in response.iter_bytes(1024 * 1024):
                    written += len(chunk)
                    if written > max_bytes:
                        _fail_import(db, project, "file_too_large", "The video is too large.")
                        raise JobFailure("file_too_large", "The video is too large.")
                    handle.write(chunk)
            if written == 0:
                raise JobFailure("empty_file", "The link returned an empty file.")
            get_storage().save_bytes(storage_key, target.read_bytes())
    finally:
        response.close()
        client.close()

    asset = Asset(
        workspace_id=project.workspace_id,
        project_id=project.id,
        asset_type="source_video",
        source_type="url",
        source_ref=url[:1000],
        storage_key=storage_key,
        original_filename=Path(urlparse(url).path).name[:300] or "imported-video.mp4",
        mime_type="video/mp4",
        file_size=written,
        processing_status=ASSET_UPLOADED,
    )
    db.add(asset)
    db.flush()
    project.error_code = None
    project.error_message = None
    enqueue(
        db,
        workspace_id=project.workspace_id,
        project_id=project.id,
        asset_id=asset.id,
        job_type="probe_asset",
        payload={"asset_id": asset.id},
        idempotency_key=f"probe_asset:{asset.id}",
        commit=False,
    )
    db.commit()
    return {"asset_id": asset.id, "bytes": written}


def _fail_import(db, project: Project, code: str, message: str) -> None:
    from ..constants import PROJECT_FAILED

    project.status = PROJECT_FAILED
    project.error_code = code
    project.error_message = message
    db.commit()


# ------------------------------------------------------------------- YouTube
YOUTUBE_ID = re.compile(r"(?:v=|youtu\.be/|shorts/|embed/)([A-Za-z0-9_-]{11})")
TIMESTAMP_LINE = re.compile(r"^\s*[([]?((?:\d{1,2}:)?\d{1,2}:\d{2})[)\]]?\s*[–\-—:]\s*(.+)$")


def validate_youtube_url(url: str) -> str:
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    if host not in YOUTUBE_HOSTS:
        raise ImportError_("not_youtube", "This is not a YouTube link.")
    match = YOUTUBE_ID.search(url)
    if not match:
        raise ImportError_("not_youtube", "The YouTube link has no video id.")
    return match.group(1)


def _seconds(stamp: str) -> int:
    parts = [int(item) for item in stamp.split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return parts[0] * 60 + parts[1]


def fetch_youtube_metadata(url: str) -> dict:
    settings = get_settings()
    if not settings.youtube_api_key:
        raise ApiError(
            503,
            "provider_not_configured",
            "YouTube link import needs KLIPPD_YOUTUBE_API_KEY. Add a YouTube Data API key.",
        )
    video_id = validate_youtube_url(url)
    try:
        response = httpx.get(
            "https://www.googleapis.com/youtube/v3/videos",
            params={
                "part": "snippet,contentDetails",
                "id": video_id,
                "key": settings.youtube_api_key,
            },
            timeout=TIMEOUT,
        )
    except httpx.HTTPError as exc:
        raise ApiError(502, "youtube_unreachable", "YouTube could not be reached.") from exc
    if response.status_code != 200:
        raise ApiError(
            502,
            "youtube_error",
            "YouTube returned an error for this link.",
            {"status": response.status_code},
        )
    items = (response.json() or {}).get("items") or []
    if not items:
        raise ApiError(404, "youtube_not_found", "This YouTube video was not found.")
    item = items[0]
    snippet = item.get("snippet") or {}
    details = item.get("contentDetails") or {}
    duration = details.get("duration") or ""
    match = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", duration)
    seconds = None
    if match:
        seconds = int(match.group(1) or 0) * 3600 + int(match.group(2) or 0) * 60 + int(match.group(3) or 0)
    chapters = []
    for line in (snippet.get("description") or "").splitlines():
        found = TIMESTAMP_LINE.match(line)
        if found:
            chapters.append({"start_seconds": _seconds(found.group(1)), "title": found.group(2).strip()[:120]})
    return {
        "video_id": video_id,
        "title": snippet.get("title") or "Untitled video",
        "channel_title": snippet.get("channelTitle"),
        "description": (snippet.get("description") or "")[:4000] or None,
        "thumbnail_url": ((snippet.get("thumbnails") or {}).get("high") or {}).get("url"),
        "duration_seconds": seconds,
        "chapters": chapters[:60],
        "note": (
            "This is metadata only. YouTube does not provide the file. "
            "Ask the creator for the original video, or upload it with rights."
        ),
    }

"""Object storage boundary.

Two adapters implement the same contract:

* ``LocalStorage`` - files on disk under ``KLIPPD_DATA_DIR/storage`` (default),
* ``S3Storage`` - any S3-compatible service (AWS S3, Cloudflare R2, MinIO),
  called over HTTPS with AWS Signature Version 4.

Opaque keys are used everywhere, so no request can escape the bucket root.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote

import httpx

from .config import Settings, get_settings
from .errors import ApiError

SAFE_KEY = re.compile(r"^[A-Za-z0-9._/-]+$")
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


class StorageError(Exception):
    pass


class Storage:
    """Abstract storage contract."""

    def save_bytes(self, key: str, data: bytes) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def save_stream(self, key: str, stream: BinaryIO, max_bytes: int) -> int:  # pragma: no cover
        raise NotImplementedError

    def local_path(self, key: str) -> Path:  # pragma: no cover
        raise NotImplementedError

    def read_bytes(self, key: str) -> bytes:  # pragma: no cover
        raise NotImplementedError

    def delete(self, key: str) -> None:  # pragma: no cover
        raise NotImplementedError

    def exists(self, key: str) -> bool:  # pragma: no cover
        raise NotImplementedError

    def size(self, key: str) -> int:  # pragma: no cover
        raise NotImplementedError

    def copy(self, source_key: str, destination_key: str) -> None:  # pragma: no cover - interface
        self.save_bytes(destination_key, self.read_bytes(source_key))

    def presigned_get_url(self, key: str, expires_seconds: int = 900) -> str | None:
        """A direct URL to the object, when the backend supports it."""
        return None

    # -- small, stable aliases used by new code ---------------------------
    def put(self, key: str, data: bytes) -> str:
        return self.save_bytes(key, data)

    def get(self, key: str) -> bytes:
        return self.read_bytes(key)

    def signed_url(self, key: str, expires_seconds: int = 900) -> str | None:
        return self.presigned_get_url(key, expires_seconds)


class LocalStorage(Storage):
    """Files on disk under ``KLIPPD_DATA_DIR/storage``."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        if not SAFE_KEY.match(key) or ".." in key.split("/"):
            raise StorageError("Invalid storage key.")
        path = (self.root / key).resolve()
        if not str(path).startswith(str(self.root.resolve())):
            raise StorageError("Invalid storage key.")
        return path

    def save_bytes(self, key: str, data: bytes) -> str:
        path = self._resolve(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        with open(tmp, "wb") as handle:
            handle.write(data)
        tmp.replace(path)
        return key

    def save_stream(self, key: str, stream: BinaryIO, max_bytes: int) -> int:
        path = self._resolve(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        written = 0
        with open(tmp, "wb") as handle:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    handle.close()
                    tmp.unlink(missing_ok=True)
                    raise StorageError("The file is larger than the allowed upload size.")
                handle.write(chunk)
        if written == 0:
            tmp.unlink(missing_ok=True)
            raise StorageError("The uploaded file is empty.")
        tmp.replace(path)
        return written

    def local_path(self, key: str) -> Path:
        return self._resolve(key)

    def read_bytes(self, key: str) -> bytes:
        return self._resolve(key).read_bytes()

    def delete(self, key: str) -> None:
        self._resolve(key).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self._resolve(key).is_file()

    def size(self, key: str) -> int:
        return self._resolve(key).stat().st_size

    def copy(self, source_key: str, destination_key: str) -> None:
        source = self._resolve(source_key)
        destination = self._resolve(destination_key)
        destination.parent.mkdir(parents=True, exist_ok=True)
        tmp = destination.with_suffix(destination.suffix + ".part")
        shutil.copyfile(source, tmp)
        tmp.replace(destination)


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hmac(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest()


def _quote_path(value: str) -> str:
    return quote(value, safe="/-_.~")


def _quote_query(value: str) -> str:
    return quote(str(value), safe="-_.~")


class S3Storage(Storage):
    """S3-compatible object storage with AWS Signature Version 4.

    Works with AWS S3, Cloudflare R2 and MinIO. Path-style addressing is used
    so custom endpoints work without DNS changes.

    ``local_path`` keeps a small on-disk cache for FFmpeg. Each cache entry is
    named after the object ETag and size, so a changed object never returns a
    stale file. The cache is trimmed to ``KLIPPD_STORAGE_CACHE_MB``.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        settings = settings or get_settings()
        missing = [
            name
            for name, value in {
                "KLIPPD_STORAGE_BUCKET": settings.storage_bucket,
                "KLIPPD_STORAGE_ACCESS_KEY": settings.storage_access_key,
                "KLIPPD_STORAGE_SECRET_KEY": settings.storage_secret_key,
            }.items()
            if not value
        ]
        if missing:
            raise ApiError(
                503,
                "storage_not_configured",
                "S3 storage needs a bucket and keys. Set " + ", ".join(missing) + ".",
            )
        self.bucket = settings.storage_bucket
        self.region = settings.storage_region or "us-east-1"
        endpoint = settings.storage_endpoint or f"https://s3.{self.region}.amazonaws.com"
        self.endpoint = endpoint.rstrip("/")
        self.base_url = httpx.URL(self.endpoint)
        self.host = self.base_url.netloc.decode()
        self.base_path = self.base_url.path.rstrip("/")
        self.access_key = settings.storage_access_key
        self.secret_key = settings.storage_secret_key
        self.cache_dir = settings.work_path / "s3-cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.spool_dir = settings.work_path / "uploads"
        self.spool_dir.mkdir(parents=True, exist_ok=True)
        self.cache_limit_bytes = max(0, int(settings.storage_cache_mb)) * 1024 * 1024
        self._remove_stale_parts()

    # -- keys and cache ----------------------------------------------------
    def _validate_key(self, key: str) -> None:
        if not SAFE_KEY.match(key) or ".." in key.split("/"):
            raise StorageError("Invalid storage key.")

    def _object_url(self, key: str) -> str:
        self._validate_key(key)
        return f"{self.endpoint}{self.base_path}/{self.bucket}/{key}"

    def _cache_prefix(self, key: str) -> str:
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]

    def _drop_cached_key(self, key: str, keep: Path | None = None) -> None:
        prefix = self._cache_prefix(key)
        for path in self.cache_dir.glob(f"{prefix}-*"):
            if keep is not None and path == keep:
                continue
            if path.is_file():
                path.unlink(missing_ok=True)

    def _remove_stale_parts(self) -> None:
        for path in self.cache_dir.glob("*.part"):
            if path.is_file():
                path.unlink(missing_ok=True)

    def _prune_cache(self, keep: Path | None = None) -> None:
        """Keep the cache under its size limit. The file just requested stays."""
        files = [path for path in self.cache_dir.iterdir() if path.is_file()]
        if self.cache_limit_bytes <= 0:
            for path in files:
                if keep is None or path != keep:
                    path.unlink(missing_ok=True)
            return
        entries = []
        for path in files:
            try:
                entries.append((path.stat().st_mtime, path.stat().st_size, path))
            except OSError:
                continue
        total = sum(size for _, size, _ in entries)
        if total <= self.cache_limit_bytes:
            return
        for _, size, path in sorted(entries):
            if keep is not None and path == keep:
                continue
            if total <= self.cache_limit_bytes:
                break
            path.unlink(missing_ok=True)
            total -= size

    # -- signing -----------------------------------------------------------
    def _signature_headers(
        self,
        method: str,
        url: str,
        payload_hash: str,
        *,
        extra_signed: dict[str, str] | None = None,
        now: datetime | None = None,
    ) -> dict[str, str]:
        moment = now or datetime.now(timezone.utc)
        amz_date = moment.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = moment.strftime("%Y%m%d")
        parsed = httpx.URL(url)
        canonical_uri = _quote_path(parsed.raw_path.decode("ascii").split("?")[0]) if parsed.raw_path else "/"
        canonical_query = "&".join(
            f"{_quote_query(k)}={_quote_query(v)}"
            for k, v in sorted(parsed.params.multi_items())
        )
        headers_to_sign: dict[str, str] = {
            "host": self.host,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        for name, value in (extra_signed or {}).items():
            headers_to_sign[name.lower()] = " ".join(str(value).strip().split())
        signed_names = sorted(headers_to_sign)
        signed_headers = ";".join(signed_names)
        canonical_headers = "".join(
            f"{name}:{headers_to_sign[name]}\n" for name in signed_names
        )
        canonical_request = "\n".join(
            [method, canonical_uri, canonical_query, canonical_headers, signed_headers, payload_hash]
        )
        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        string_to_sign = "\n".join(
            ["AWS4-HMAC-SHA256", amz_date, scope, _sha256_hex(canonical_request.encode())]
        )
        key = ("AWS4" + self.secret_key).encode("utf-8")
        signing_key = _hmac(_hmac(_hmac(_hmac(key, date_stamp), self.region), "s3"), "aws4_request")
        signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        return {
            "Host": self.host,
            "x-amz-date": amz_date,
            "x-amz-content-sha256": payload_hash,
            "Authorization": (
                f"AWS4-HMAC-SHA256 Credential={self.access_key}/{scope}, "
                f"SignedHeaders={signed_headers}, Signature={signature}"
            ),
        }

    def _request(
        self,
        method: str,
        key: str,
        *,
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = 300,
    ) -> httpx.Response:
        payload_hash = _sha256_hex(content or b"")
        url = self._object_url(key)
        extra_signed = {
            name: value
            for name, value in (headers or {}).items()
            if name.lower().startswith("x-amz-")
        }
        signed = self._signature_headers(method, url, payload_hash, extra_signed=extra_signed)
        merged = {**signed, **(headers or {})}
        try:
            return httpx.request(method, url, content=content, headers=merged, timeout=timeout)
        except httpx.HTTPError as exc:
            raise StorageError("The storage service could not be reached.") from exc

    def _put_file(self, key: str, path: Path, payload_hash: str, content_type: str) -> None:
        url = self._object_url(key)
        signed = self._signature_headers("PUT", url, payload_hash)
        size = path.stat().st_size
        headers = {
            **signed,
            "Content-Type": content_type,
            "Content-Length": str(size),
        }

        def chunks():
            with open(path, "rb") as handle:
                while True:
                    chunk = handle.read(1024 * 1024)
                    if not chunk:
                        break
                    yield chunk

        try:
            response = httpx.request("PUT", url, content=chunks(), headers=headers, timeout=600)
        except httpx.HTTPError as exc:
            raise StorageError("The storage service could not be reached.") from exc
        if response.status_code >= 300:
            raise StorageError(f"The storage service rejected the file (HTTP {response.status_code}).")

    # -- contract ----------------------------------------------------------
    def save_bytes(self, key: str, data: bytes) -> str:
        self._validate_key(key)
        response = self._request(
            "PUT", key, content=data, headers={"Content-Type": "application/octet-stream"}
        )
        if response.status_code >= 300:
            raise StorageError(f"The storage service rejected the file (HTTP {response.status_code}).")
        self._drop_cached_key(key)
        return key

    def save_stream(self, key: str, stream: BinaryIO, max_bytes: int) -> int:
        """Spool the upload to a temporary file, then stream it to the bucket.

        No step holds the whole file in memory. The bucket gets the exact size
        and SHA-256 of the file.
        """
        self._validate_key(key)
        self.spool_dir.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.NamedTemporaryFile(dir=self.spool_dir, prefix="upload-", suffix=".part", delete=False)
        tmp_path = Path(tmp.name)
        written = 0
        digest = hashlib.sha256()
        try:
            with tmp:
                while True:
                    chunk = stream.read(1024 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > max_bytes:
                        raise StorageError("The file is larger than the allowed upload size.")
                    digest.update(chunk)
                    tmp.write(chunk)
            if written == 0:
                raise StorageError("The uploaded file is empty.")
            self._put_file(key, tmp_path, digest.hexdigest(), "application/octet-stream")
            self._drop_cached_key(key)
            return written
        finally:
            tmp_path.unlink(missing_ok=True)

    def read_bytes(self, key: str) -> bytes:
        response = self._request("GET", key)
        if response.status_code == 404:
            raise StorageError("The stored file does not exist.")
        if response.status_code >= 300:
            raise StorageError(f"The storage service could not return the file (HTTP {response.status_code}).")
        return response.content

    def local_path(self, key: str) -> Path:
        """Download the object to the work directory for FFmpeg.

        The cache file name includes the object ETag and size, so a changed
        object is fetched again and the old copy is removed.
        """
        self._validate_key(key)
        head = self._request("HEAD", key)
        if head.status_code == 404:
            raise StorageError("The stored file does not exist.")
        if head.status_code >= 300:
            raise StorageError(f"The storage service could not read the file (HTTP {head.status_code}).")
        etag = (head.headers.get("etag") or "").strip().strip('"')
        expected_size = int(head.headers.get("content-length") or 0)
        prefix = self._cache_prefix(key)
        stamp = hashlib.sha256(f"{key}|{etag}|{expected_size}".encode("utf-8")).hexdigest()[:16]
        suffix = Path(key).suffix
        target = self.cache_dir / f"{prefix}-{stamp}{suffix}"
        if target.is_file() and target.stat().st_size == expected_size:
            try:
                os.utime(target, None)
            except OSError:
                pass
            return target

        self._drop_cached_key(key, keep=target)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".part")
        url = self._object_url(key)
        signed = self._signature_headers("GET", url, EMPTY_SHA256)
        try:
            with httpx.stream("GET", url, headers=signed, timeout=600) as response:
                if response.status_code == 404:
                    raise StorageError("The stored file does not exist.")
                if response.status_code >= 300:
                    raise StorageError(
                        f"The storage service could not return the file (HTTP {response.status_code})."
                    )
                with open(tmp, "wb") as handle:
                    for chunk in response.iter_bytes(1024 * 1024):
                        handle.write(chunk)
            if tmp.stat().st_size != expected_size:
                raise StorageError("The stored file changed during download. Try again.")
            tmp.replace(target)
        except httpx.HTTPError as exc:
            tmp.unlink(missing_ok=True)
            raise StorageError("The storage service could not be reached.") from exc
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        self._prune_cache(keep=target)
        return target

    def delete(self, key: str) -> None:
        self._request("DELETE", key)
        self._drop_cached_key(key)

    def exists(self, key: str) -> bool:
        response = self._request("HEAD", key)
        return response.status_code == 200

    def size(self, key: str) -> int:
        response = self._request("HEAD", key)
        if response.status_code >= 300:
            raise StorageError("The stored file does not exist.")
        return int(response.headers.get("content-length", "0"))

    def copy(self, source_key: str, destination_key: str) -> None:
        """Server-side copy inside the bucket."""
        self._validate_key(source_key)
        self._validate_key(destination_key)
        if source_key == destination_key:
            return
        source_header = f"/{self.bucket}/{_quote_path(source_key)}"
        response = self._request(
            "PUT",
            destination_key,
            content=b"",
            headers={"x-amz-copy-source": source_header},
        )
        if response.status_code >= 300:
            raise StorageError(f"The storage service rejected the copy (HTTP {response.status_code}).")
        if b"<Error>" in (response.content or b""):
            raise StorageError("The storage service could not copy the file.")
        self._drop_cached_key(destination_key)

    def presigned_get_url(self, key: str, expires_seconds: int = 900) -> str | None:
        self._validate_key(key)
        now = datetime.now(timezone.utc)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        url = self._object_url(key)
        canonical_uri = _quote_path(httpx.URL(url).raw_path.decode("ascii").split("?")[0])
        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        query = {
            "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
            "X-Amz-Credential": f"{self.access_key}/{scope}",
            "X-Amz-Date": amz_date,
            "X-Amz-Expires": str(expires_seconds),
            "X-Amz-SignedHeaders": "host",
        }
        canonical_query = "&".join(
            f"{_quote_query(k)}={_quote_query(v)}" for k, v in sorted(query.items())
        )
        canonical_request = "\n".join(
            ["GET", canonical_uri, canonical_query, f"host:{self.host}\n", "host", "UNSIGNED-PAYLOAD"]
        )
        string_to_sign = "\n".join(
            ["AWS4-HMAC-SHA256", amz_date, scope, _sha256_hex(canonical_request.encode())]
        )
        key_bytes = ("AWS4" + self.secret_key).encode("utf-8")
        signing_key = _hmac(_hmac(_hmac(_hmac(key_bytes, date_stamp), self.region), "s3"), "aws4_request")
        signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{self.endpoint}{canonical_uri}?{canonical_query}&X-Amz-Signature={signature}"


@lru_cache
def get_storage() -> Storage:
    settings = get_settings()
    provider = settings.storage_provider.lower()
    if provider == "local":
        return LocalStorage(settings.storage_path)
    if provider in {"s3", "r2", "minio"}:
        return S3Storage()
    raise ApiError(503, "storage_not_configured", f"Unknown storage provider: {provider}")


def checksum_file(key: str) -> str:
    storage = get_storage()
    digest = hashlib.sha256()
    with open(storage.local_path(key), "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_to_workspace(source_key: str, destination_key: str) -> None:
    get_storage().copy(source_key, destination_key)

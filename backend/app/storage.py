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
import re
import shutil
import tempfile
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import BinaryIO

import httpx

from .config import get_settings
from .errors import ApiError

SAFE_KEY = re.compile(r"^[A-Za-z0-9._/-]+$")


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


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hmac(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest()


class S3Storage(Storage):
    """S3-compatible object storage with AWS Signature Version 4.

    Works with AWS S3, Cloudflare R2 and MinIO. Path-style addressing is used
    so custom endpoints work without DNS changes.

    The adapter has not been run against a live bucket in this project. Check
    it against your provider before production use.
    """

    def __init__(self) -> None:
        settings = get_settings()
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
        self.access_key = settings.storage_access_key
        self.secret_key = settings.storage_secret_key
        self.cache_dir = settings.work_path / "s3-cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    # -- signing -----------------------------------------------------------
    def _object_url(self, key: str) -> str:
        if not SAFE_KEY.match(key) or ".." in key.split("/"):
            raise StorageError("Invalid storage key.")
        return f"{self.endpoint}/{self.bucket}/{key}"

    def _signature_headers(
        self, method: str, url: str, payload_hash: str, *, now: datetime | None = None
    ) -> dict[str, str]:
        moment = now or datetime.now(timezone.utc)
        amz_date = moment.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = moment.strftime("%Y%m%d")
        parsed = httpx.URL(url)
        canonical_uri = parsed.path or "/"
        canonical_query = "&".join(f"{k}={v}" for k, v in sorted(parsed.params.multi_items()))
        signed_headers = "host;x-amz-content-sha256;x-amz-date"
        canonical_headers = (
            f"host:{self.host}\n"
            f"x-amz-content-sha256:{payload_hash}\n"
            f"x-amz-date:{amz_date}\n"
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
        import hashlib as _hash

        payload_hash = _hash.sha256(content or b"").hexdigest()
        url = self._object_url(key)
        signed = self._signature_headers(method, url, payload_hash)
        merged = {**signed, **(headers or {})}
        try:
            return httpx.request(method, url, content=content, headers=merged, timeout=timeout)
        except httpx.HTTPError as exc:
            raise StorageError("The storage service could not be reached.") from exc

    # -- contract ----------------------------------------------------------
    def save_bytes(self, key: str, data: bytes) -> str:
        response = self._request("PUT", key, content=data, headers={"Content-Type": "application/octet-stream"})
        if response.status_code >= 300:
            raise StorageError(f"The storage service rejected the file (HTTP {response.status_code}).")
        return key

    def save_stream(self, key: str, stream: BinaryIO, max_bytes: int) -> int:
        # S3 needs the length up front, so spool to a temporary file first.
        written = 0
        with tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024) as spool:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise StorageError("The file is larger than the allowed upload size.")
                spool.write(chunk)
            if written == 0:
                raise StorageError("The uploaded file is empty.")
            spool.seek(0)
            data = spool.read()
        self.save_bytes(key, data)
        return written

    def read_bytes(self, key: str) -> bytes:
        response = self._request("GET", key)
        if response.status_code == 404:
            raise StorageError("The stored file does not exist.")
        if response.status_code >= 300:
            raise StorageError(f"The storage service could not return the file (HTTP {response.status_code}).")
        return response.content

    def local_path(self, key: str) -> Path:
        """Download the object to the work directory for FFmpeg."""
        target = self.cache_dir / _sha256_hex(key.encode())[:20] + Path(key).suffix
        if target.is_file():
            return target
        target.write_bytes(self.read_bytes(key))
        return target

    def delete(self, key: str) -> None:
        self._request("DELETE", key)

    def exists(self, key: str) -> bool:
        response = self._request("HEAD", key)
        return response.status_code == 200

    def size(self, key: str) -> int:
        response = self._request("HEAD", key)
        if response.status_code >= 300:
            raise StorageError("The stored file does not exist.")
        return int(response.headers.get("content-length", "0"))

    def presigned_get_url(self, key: str, expires_seconds: int = 900) -> str | None:
        now = datetime.now(timezone.utc)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        parsed = httpx.URL(self._object_url(key))
        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        query = {
            "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
            "X-Amz-Credential": f"{self.access_key}/{scope}",
            "X-Amz-Date": amz_date,
            "X-Amz-Expires": str(expires_seconds),
            "X-Amz-SignedHeaders": "host",
        }
        canonical_query = "&".join(f"{k}={v}" for k, v in sorted(query.items()))
        canonical_request = "\n".join(
            ["GET", parsed.path, canonical_query, f"host:{self.host}\n", "host", "UNSIGNED-PAYLOAD"]
        )
        string_to_sign = "\n".join(
            ["AWS4-HMAC-SHA256", amz_date, scope, _sha256_hex(canonical_request.encode())]
        )
        key_bytes = ("AWS4" + self.secret_key).encode("utf-8")
        signing_key = _hmac(_hmac(_hmac(_hmac(key_bytes, date_stamp), self.region), "s3"), "aws4_request")
        signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{self.endpoint}/{self.bucket}/{key}?{canonical_query}&X-Amz-Signature={signature}"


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
    storage = get_storage()
    source = storage.local_path(source_key)
    destination = storage.local_path(destination_key)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)

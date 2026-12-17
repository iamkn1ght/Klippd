"""S3 adapter tests against a live MinIO server.

Set KLIPPD_TEST_S3_ENDPOINT, KLIPPD_TEST_S3_BUCKET, KLIPPD_TEST_S3_ACCESS_KEY
and KLIPPD_TEST_S3_SECRET_KEY to run these tests. Without them they are
skipped. See backend/scripts/test_minio.sh for a local runner.
"""

from __future__ import annotations

import hashlib
import io
import os
import tracemalloc
import uuid

import httpx
import pytest

from app import storage as storage_module
from app.config import Settings
from app.storage import S3Storage, StorageError, copy_to_workspace

pytestmark = pytest.mark.skipif(
    not os.environ.get("KLIPPD_TEST_S3_ENDPOINT"),
    reason="MinIO test endpoint is not set",
)


def _make_storage(tmp_path, **overrides) -> S3Storage:
    values = {
        "app_env": "test",
        "secret_key": "test-secret-key-0123456789-abcdefghijklmnop",
        "data_dir": str(tmp_path),
        "storage_provider": "s3",
        "storage_bucket": os.environ["KLIPPD_TEST_S3_BUCKET"],
        "storage_region": os.environ.get("KLIPPD_TEST_S3_REGION", "us-east-1"),
        "storage_endpoint": os.environ["KLIPPD_TEST_S3_ENDPOINT"],
        "storage_access_key": os.environ["KLIPPD_TEST_S3_ACCESS_KEY"],
        "storage_secret_key": os.environ["KLIPPD_TEST_S3_SECRET_KEY"],
        "storage_cache_mb": 4,
    }
    values.update(overrides)
    settings = Settings(_env_file=None, **values)
    settings.ensure_dirs()
    return S3Storage(settings)


@pytest.fixture
def s3(tmp_path):
    return _make_storage(tmp_path)


def _key(name: str) -> str:
    return f"tests/{uuid.uuid4().hex}/{name}"


def test_put_get_exists_size_delete_and_signed_url(s3):
    key = _key("hello.txt")
    data = b"hello from the S3 adapter"
    s3.save_bytes(key, data)
    assert s3.exists(key)
    assert s3.size(key) == len(data)
    assert s3.read_bytes(key) == data

    url = s3.presigned_get_url(key, expires_seconds=300)
    assert url and "X-Amz-Signature=" in url
    served = httpx.get(url, timeout=20)
    assert served.status_code == 200, served.text
    assert served.content == data

    s3.delete(key)
    assert not s3.exists(key)
    with pytest.raises(StorageError):
        s3.read_bytes(key)


def test_save_stream_does_not_hold_the_file_in_memory(s3, tmp_path):
    key = _key("big.bin")
    source = tmp_path / "big.bin"
    chunk = b"klippd-stream-test-" * 4096  # about 76 KB
    size = 0
    digest = hashlib.sha256()
    with open(source, "wb") as handle:
        for _ in range(420):  # about 32 MB
            handle.write(chunk)
            digest.update(chunk)
            size += len(chunk)
    assert size > 30 * 1024 * 1024

    tracemalloc.start()
    try:
        with open(source, "rb") as stream:
            written = s3.save_stream(key, stream, max_bytes=64 * 1024 * 1024)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert written == size
    assert peak < 16 * 1024 * 1024, f"save_stream used {peak} bytes of memory"
    assert s3.size(key) == size
    downloaded = s3.local_path(key)
    assert downloaded.stat().st_size == size
    assert hashlib.sha256(downloaded.read_bytes()).hexdigest() == digest.hexdigest()

    with pytest.raises(StorageError):
        s3.save_stream(key, io.BytesIO(b"x" * 2048), max_bytes=1024)
    with pytest.raises(StorageError):
        s3.save_stream(key, io.BytesIO(b""), max_bytes=1024)


def test_cache_refreshes_when_object_changes(s3):
    key = _key("changing.txt")
    s3.save_bytes(key, b"version-one")
    first = s3.local_path(key)
    assert first.read_bytes() == b"version-one"

    # A save through the adapter drops the old copy.
    s3.save_bytes(key, b"version-two-longer")
    second = s3.local_path(key)
    assert second.read_bytes() == b"version-two-longer"
    assert second != first
    assert not first.exists()

    # A change made by another writer is detected through the ETag.
    response = s3._request("PUT", key, content=b"version-three")
    assert response.status_code < 300
    third = s3.local_path(key)
    assert third.read_bytes() == b"version-three"
    assert third != second
    assert not second.exists()


def test_cache_is_pruned_to_its_limit(tmp_path):
    s3 = _make_storage(tmp_path, storage_cache_mb=4)
    payload = b"c" * (2_500_000)
    keys = [_key(f"cache-{index}.bin") for index in range(3)]
    for key in keys:
        s3.save_bytes(key, payload)
        s3.local_path(key)
    cache_files = [path for path in s3.cache_dir.iterdir() if path.is_file()]
    total = sum(path.stat().st_size for path in cache_files)
    assert total <= 4 * 1024 * 1024
    # The most recent object still works from the cache.
    assert s3.local_path(keys[-1]).stat().st_size == len(payload)


def test_copy_to_workspace_against_minio(s3, monkeypatch):
    source_key = _key("source.bin")
    destination_key = _key("nested/destination.bin")
    data = os.urandom(150_000)
    s3.save_bytes(source_key, data)
    monkeypatch.setattr(storage_module, "get_storage", lambda: s3)

    copy_to_workspace(source_key, destination_key)
    assert s3.exists(destination_key)
    assert s3.read_bytes(destination_key) == data

    s3.delete(source_key)
    assert not s3.exists(source_key)
    assert s3.read_bytes(destination_key) == data

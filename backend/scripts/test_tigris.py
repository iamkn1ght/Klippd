#!/usr/bin/env python3
"""Safe, self-cleaning live probe for the S3 adapter (Tigris or any S3 bucket).

The script reads KLIPPD_STORAGE_* values from a local env file (or the shell)
and never prints secret values. It writes ONE tiny object, reads it back,
checks a signed GET URL, copies it server-side, then deletes both objects.
It prints how many storage requests it used.

Required variables (one name from each pair):
  KLIPPD_STORAGE_ENDPOINT       or KLIPPD_TEST_S3_ENDPOINT
  KLIPPD_STORAGE_BUCKET         or KLIPPD_TEST_S3_BUCKET
  KLIPPD_STORAGE_ACCESS_KEY     or KLIPPD_TEST_S3_ACCESS_KEY
  KLIPPD_STORAGE_SECRET_KEY     or KLIPPD_TEST_S3_SECRET_KEY

Optional:
  KLIPPD_STORAGE_REGION         or KLIPPD_TEST_S3_REGION
  (default: auto for Tigris/fly.io endpoints, us-east-1 otherwise)

Env files tried in order when --env-file is not given:
  .env.tigris, backend/.env.tigris, .env.s3, backend/.env.s3,
  .env.worker, backend/.env.worker

Usage from the repo root:
  .venv/Scripts/python.exe backend/scripts/test_tigris.py
  .venv/Scripts/python.exe backend/scripts/test_tigris.py --env-file .env.tigris
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

DEFAULT_ENV_FILES = (
    ROOT / ".env.tigris",
    ROOT / "backend" / ".env.tigris",
    ROOT / ".env.s3",
    ROOT / "backend" / ".env.s3",
    ROOT / ".env.worker",
    ROOT / "backend" / ".env.worker",
)

PAIRS = {
    "endpoint": ("KLIPPD_STORAGE_ENDPOINT", "KLIPPD_TEST_S3_ENDPOINT"),
    "bucket": ("KLIPPD_STORAGE_BUCKET", "KLIPPD_TEST_S3_BUCKET"),
    "access_key": ("KLIPPD_STORAGE_ACCESS_KEY", "KLIPPD_TEST_S3_ACCESS_KEY"),
    "secret_key": ("KLIPPD_STORAGE_SECRET_KEY", "KLIPPD_TEST_S3_SECRET_KEY"),
    "region": ("KLIPPD_STORAGE_REGION", "KLIPPD_TEST_S3_REGION"),
}


def read_env_file(path: Path) -> dict[str, str]:
    """Read simple KEY=VALUE lines. Values stay in memory and are never logged."""
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def pick(source: dict[str, str], names: tuple[str, ...]) -> str:
    for name in names:
        value = source.get(name, "").strip()
        if value:
            return value
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description="Run one self-cleaning probe against a live S3 bucket.")
    parser.add_argument("--env-file", type=Path, default=None, help="Path to an env file with the KLIPPD_STORAGE_* variables.")
    args = parser.parse_args()

    env_file = args.env_file
    if env_file is None:
        for candidate in DEFAULT_ENV_FILES:
            if candidate.is_file():
                env_file = candidate
                break

    file_values: dict[str, str] = {}
    if env_file is not None:
        if not env_file.is_file():
            print(f"Env file not found: {env_file}")
            return 2
        file_values = read_env_file(env_file)

    source: dict[str, str] = {**{k: v for k, v in os.environ.items() if k.startswith("KLIPPD_")}, **file_values}

    resolved: dict[str, str] = {}
    missing: list[str] = []
    for field, names in PAIRS.items():
        value = pick(source, names)
        if value:
            resolved[field] = value
        elif field != "region":
            missing.append(f"{names[0]} (or {names[1]})")

    if missing:
        print("Missing required S3 variables:")
        for item in missing:
            print(f"  - {item}")
        if env_file is None:
            print("No local env file found. Use --env-file .env.tigris or set the variables in your shell.")
        print("No secret values were printed.")
        return 2

    if "region" not in resolved:
        endpoint_host = resolved["endpoint"].lower()
        resolved["region"] = "auto" if "tigris" in endpoint_host or "fly.io" in endpoint_host else "us-east-1"

    if env_file is not None:
        print(f"Loaded KLIPPD_STORAGE_* values from {env_file.name}. Region: {resolved['region']}.")
    else:
        print(f"Loaded KLIPPD_STORAGE_* values from the shell. Region: {resolved['region']}.")

    import httpx

    from app.config import Settings
    from app.storage import S3Storage

    work_dir = Path(tempfile.mkdtemp(prefix="klippd-tigris-"))
    probe_id = uuid.uuid4().hex[:12]
    source_key = f"tests/tigris-probe/{probe_id}/probe.txt"
    copy_key = f"tests/tigris-probe/{probe_id}/probe-copy.txt"
    payload = f"klippd tigris probe {probe_id}\n".encode("utf-8")
    counts: dict[str, int] = {}
    results: list[tuple[str, bool, str]] = []
    deleted = {"source": False, "copy": False}

    try:
        settings = Settings(
            _env_file=None,
            app_env="test",
            secret_key="test-secret-key-0123456789-abcdefghijklmnop",
            data_dir=str(work_dir),
            storage_provider="s3",
            storage_endpoint=resolved["endpoint"],
            storage_bucket=resolved["bucket"],
            storage_region=resolved["region"],
            storage_access_key=resolved["access_key"],
            storage_secret_key=resolved["secret_key"],
            storage_cache_mb=4,
        )
        settings.ensure_dirs()
        storage = S3Storage(settings)

        original_request = storage._request

        def counting_request(method: str, key: str, **kwargs):
            counts[method.upper()] = counts.get(method.upper(), 0) + 1
            return original_request(method, key, **kwargs)

        storage._request = counting_request  # count every bucket request

        def check(name: str, ok: bool, detail: str = "") -> None:
            results.append((name, ok, detail))
            print(f"{'PASS' if ok else 'FAIL'} {name}" + (f" ({detail})" if detail else ""))

        # 1. Write one tiny object.
        try:
            storage.save_bytes(source_key, payload)
            check("write tiny object", True, f"{len(payload)} bytes")
        except Exception as exc:  # noqa: BLE001 - report plainly, never print secrets
            check("write tiny object", False, exc.__class__.__name__)

        if all(ok for _, ok, _ in results):
            # 2. Read it back.
            try:
                got = storage.read_bytes(source_key)
                check("read back matches", got == payload)
            except Exception as exc:  # noqa: BLE001
                check("read back matches", False, exc.__class__.__name__)

            # 3. Signed URL GET.
            try:
                url = storage.presigned_get_url(source_key, expires_seconds=120)
                has_signature = bool(url and "X-Amz-Signature=" in url)
                served = httpx.get(url, timeout=20) if url else None
                counts["GET(signed)"] = counts.get("GET(signed)", 0) + (1 if served is not None else 0)
                check(
                    "signed URL GET",
                    bool(has_signature and served is not None and served.status_code == 200 and served.content == payload),
                    f"HTTP {served.status_code}" if served is not None else "no URL",
                )
            except Exception as exc:  # noqa: BLE001
                check("signed URL GET", False, exc.__class__.__name__)

            # 4. Server-side copy.
            try:
                storage.copy(source_key, copy_key)
                copied = storage.read_bytes(copy_key)
                check("server-side copy", copied == payload)
            except Exception as exc:  # noqa: BLE001
                check("server-side copy", False, exc.__class__.__name__)

        # 5. Delete both objects (also runs when an earlier step failed).
        for label, key in (("source", source_key), ("copy", copy_key)):
            state = deleted["source"] if label == "source" else deleted["copy"]
            if state:
                continue
            try:
                storage.delete(key)
                deleted[label] = True
            except Exception as exc:  # noqa: BLE001
                print(f"WARN delete {label} failed ({exc.__class__.__name__}); it may still exist under tests/tigris-probe/{probe_id}/")
        try:
            remains = storage.exists(source_key) or storage.exists(copy_key)
            check("objects removed", not remains)
        except Exception as exc:  # noqa: BLE001
            check("objects removed", False, exc.__class__.__name__)

        total_requests = sum(counts.values())
        breakdown = ", ".join(f"{name} {value}" for name, value in sorted(counts.items()))
        print(f"Requests used: {total_requests} ({breakdown})")

        failed = [name for name, ok, _ in results if not ok]
        if failed:
            print(f"S3 probe failed: {', '.join(failed)}.")
            return 1
        print("S3 probe passed.")
        return 0
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())

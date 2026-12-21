#!/usr/bin/env python3
"""Run the live S3 adapter tests against Tigris or another S3-compatible bucket.

Credentials come from an env file or the current environment. The script never
prints values. It accepts either the Render-style names or the test names:

  Required (one name from each pair):
    KLIPPD_STORAGE_ENDPOINT       or KLIPPD_TEST_S3_ENDPOINT
    KLIPPD_STORAGE_BUCKET         or KLIPPD_TEST_S3_BUCKET
    KLIPPD_STORAGE_ACCESS_KEY     or KLIPPD_TEST_S3_ACCESS_KEY
    KLIPPD_STORAGE_SECRET_KEY     or KLIPPD_TEST_S3_SECRET_KEY

  Optional:
    KLIPPD_STORAGE_REGION         or KLIPPD_TEST_S3_REGION
    (default: auto for Tigris, us-east-1 otherwise)

Usage from the repo root:
  .venv/Scripts/python.exe backend/scripts/test_tigris.py
  .venv/Scripts/python.exe backend/scripts/test_tigris.py --env-file .env.tigris
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
DEFAULT_ENV_FILES = (
    ROOT / ".env.tigris",
    ROOT / "backend" / ".env.tigris",
    ROOT / ".env.s3",
    ROOT / "backend" / ".env.s3",
)

PAIRS = {
    "endpoint": ("KLIPPD_TEST_S3_ENDPOINT", "KLIPPD_STORAGE_ENDPOINT"),
    "bucket": ("KLIPPD_TEST_S3_BUCKET", "KLIPPD_STORAGE_BUCKET"),
    "access_key": ("KLIPPD_TEST_S3_ACCESS_KEY", "KLIPPD_STORAGE_ACCESS_KEY"),
    "secret_key": ("KLIPPD_TEST_S3_SECRET_KEY", "KLIPPD_STORAGE_SECRET_KEY"),
    "region": ("KLIPPD_TEST_S3_REGION", "KLIPPD_STORAGE_REGION"),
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


def pick(source: dict[str, str], names: tuple[str, ...]) -> tuple[str, str]:
    for name in names:
        value = source.get(name, "")
        if value:
            return value, name
    return "", names[0]


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the S3 adapter tests against a live bucket.")
    parser.add_argument("--env-file", type=Path, default=None, help="Path to an env file with the S3 variables.")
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

    source: dict[str, str] = {**file_values, **{k: v for k, v in os.environ.items() if k.startswith("KLIPPD_")}}

    resolved: dict[str, str] = {}
    missing: list[str] = []
    for field, names in PAIRS.items():
        value, _ = pick(source, names)
        if value:
            resolved[field] = value
        elif field != "region":
            missing.append(f"{names[0]} (or {names[1]})")

    if missing:
        print("Missing required S3 test variables:")
        for item in missing:
            print(f"  - {item}")
        if env_file is None:
            print("No local env file found. Use --env-file .env.tigris or set the variables in your shell.")
        print("No secret values were printed.")
        return 2

    if "region" not in resolved:
        endpoint_host = resolved["endpoint"].lower()
        resolved["region"] = "auto" if "tigris" in endpoint_host or "fly.io" in endpoint_host else "us-east-1"

    child_env = os.environ.copy()
    child_env.update(
        {
            "KLIPPD_TEST_S3_ENDPOINT": resolved["endpoint"],
            "KLIPPD_TEST_S3_BUCKET": resolved["bucket"],
            "KLIPPD_TEST_S3_ACCESS_KEY": resolved["access_key"],
            "KLIPPD_TEST_S3_SECRET_KEY": resolved["secret_key"],
            "KLIPPD_TEST_S3_REGION": resolved["region"],
            "KLIPPD_STORAGE_PROVIDER": "local",
            "KLIPPD_RATE_LIMIT_ENABLED": "false",
        }
    )
    if env_file is not None:
        print(f"Loaded S3 test variables from {env_file.name}.")
    else:
        print("Loaded S3 test variables from the shell environment.")
    print(f"Endpoint, bucket and keys are set. Region: {resolved['region']}.")
    print("Running backend/tests/test_storage_s3.py against the live bucket...")

    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:logging", "tests/test_storage_s3.py"],
        cwd=BACKEND,
        env=child_env,
    )
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())

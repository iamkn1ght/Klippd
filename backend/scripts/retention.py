"""Apply the retention policy.

Usage:
    python -m scripts.retention            # report only (dry run)
    python -m scripts.retention --apply    # delete what the policy allows

The policy is read from KLIPPD_RETENTION_DAYS, KLIPPD_RETENTION_JOB_DAYS and
KLIPPD_RETENTION_AUDIT_LOG_DAYS. A value of 0 turns that rule off.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402
from app.db import SessionLocal, init_db  # noqa: E402
from app.services.privacy import apply_retention  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply the Klippd retention policy.")
    parser.add_argument("--apply", action="store_true", help="Delete data. Without it, only report.")
    args = parser.parse_args()

    settings = get_settings()
    settings.ensure_dirs()
    init_db()
    db = SessionLocal()
    try:
        result = apply_retention(db, dry_run=not args.apply)
    finally:
        db.close()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

"""Give one user access to the staff Admin area.

Usage:
    python scripts/make_staff.py you@example.com
    python scripts/make_staff.py you@example.com --remove
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.db import SessionLocal, init_db  # noqa: E402
from app.models import User  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Set or remove staff access for one user.")
    parser.add_argument("email")
    parser.add_argument("--remove", action="store_true", help="Remove staff access instead.")
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        user = db.scalar(select(User).where(User.email == args.email.lower().strip()))
        if user is None:
            print(f"No user with email {args.email}.")
            raise SystemExit(1)
        user.is_staff = not args.remove
        db.commit()
        state = "staff" if user.is_staff else "normal user"
        print(f"{user.email} is now {state}.")
    finally:
        db.close()


if __name__ == "__main__":
    main()

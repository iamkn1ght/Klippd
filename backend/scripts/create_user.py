"""Create a user and workspace.

Usage:
    python scripts/create_user.py email@example.com "password" "Workspace name"
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.constants import ROLE_OWNER  # noqa: E402
from app.db import SessionLocal, init_db  # noqa: E402
from app.models import User, Workspace, WorkspaceMember  # noqa: E402
from app.security import hash_password  # noqa: E402


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    email = sys.argv[1].lower().strip()
    password = sys.argv[2]
    workspace_name = sys.argv[3] if len(sys.argv) > 3 else f"{email.split('@')[0]}'s workspace"
    if len(password) < 8:
        print("Password must be at least 8 characters.")
        return 1

    init_db()
    db = SessionLocal()
    try:
        if db.scalar(select(User).where(User.email == email)) is not None:
            print(f"A user with {email} already exists.")
            return 1
        user = User(email=email, password_hash=hash_password(password), display_name=email.split("@")[0])
        db.add(user)
        db.flush()
        workspace = Workspace(name=workspace_name, owner_user_id=user.id)
        db.add(workspace)
        db.flush()
        db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=ROLE_OWNER))
        db.commit()
        print(f"Created user {email} and workspace {workspace.id}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())

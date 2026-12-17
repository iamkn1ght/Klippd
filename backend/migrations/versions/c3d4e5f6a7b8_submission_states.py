"""submission states and unique post link

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-12-15 20:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, Sequence[str], None] = "b2c3d4e5f6a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Rename old states to the spec names.
    op.execute("UPDATE submissions SET status = 'pending' WHERE status = 'submitted'")
    op.execute("UPDATE submissions SET status = 'approved' WHERE status IN ('accepted', 'paid')")
    # The duplicate guard is held by the database, so it also works under races.
    op.create_index(
        "uq_submissions_workspace_post_url",
        "submissions",
        ["workspace_id", "post_url"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_submissions_workspace_post_url", table_name="submissions")
    op.execute("UPDATE submissions SET status = 'accepted' WHERE status = 'approved'")
    op.execute("UPDATE submissions SET status = 'submitted' WHERE status = 'pending'")

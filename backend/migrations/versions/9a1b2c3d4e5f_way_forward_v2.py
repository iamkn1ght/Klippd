"""way forward v2: admin, campaigns, submissions, evaluation, import sources

Revision ID: 9a1b2c3d4e5f
Revises: 7b1c2d4e9f01
Create Date: 2026-12-11 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "9a1b2c3d4e5f"
down_revision: Union[str, Sequence[str], None] = "7b1c2d4e9f01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("is_staff", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("projects", sa.Column("campaign_id", sa.String(length=36), nullable=True))
    op.create_index("ix_projects_campaign_id", "projects", ["campaign_id"])
    op.add_column(
        "assets",
        sa.Column("source_type", sa.String(length=20), nullable=False, server_default="upload"),
    )
    op.add_column("assets", sa.Column("source_ref", sa.String(length=1000), nullable=True))

    op.create_table(
        "campaigns",
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("platforms_json", sa.Text(), nullable=False),
        sa.Column("rate_per_1k", sa.Float(), nullable=True),
        sa.Column("min_payout", sa.Float(), nullable=True),
        sa.Column("cap_per_clip", sa.Float(), nullable=True),
        sa.Column("min_len_s", sa.Integer(), nullable=False),
        sa.Column("max_len_s", sa.Integer(), nullable=False),
        sa.Column("required_hashtags_json", sa.Text(), nullable=False),
        sa.Column("required_caption_text", sa.String(length=300), nullable=True),
        sa.Column("overlay_asset_id", sa.String(length=36), nullable=True),
        sa.Column("overlay_position", sa.String(length=20), nullable=False),
        sa.Column("fan_page_required", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_campaigns_workspace_id", "campaigns", ["workspace_id"])

    op.create_table(
        "submissions",
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("clip_id", sa.String(length=36), nullable=False),
        sa.Column("campaign_id", sa.String(length=36), nullable=True),
        sa.Column("platform", sa.String(length=40), nullable=False),
        sa.Column("post_url", sa.String(length=1000), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("rejection_reason", sa.String(length=500), nullable=True),
        sa.Column("views", sa.Integer(), nullable=True),
        sa.Column("estimated_earnings", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["clip_id"], ["clips.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["campaign_id"], ["campaigns.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_submissions_workspace_id", "submissions", ["workspace_id"])
    op.create_index("ix_submissions_clip_id", "submissions", ["clip_id"])
    op.create_index("ix_submissions_campaign_id", "submissions", ["campaign_id"])

    op.create_table(
        "evaluation_items",
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("source_url", sa.String(length=1000), nullable=True),
        sa.Column("licensed_confirmed", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_evaluation_items_workspace_id", "evaluation_items", ["workspace_id"])

    op.create_table(
        "evaluation_ratings",
        sa.Column("evaluation_item_id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("clip_id", sa.String(length=36), nullable=True),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("usable", sa.Boolean(), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["evaluation_item_id"], ["evaluation_items.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["clip_id"], ["clips.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_evaluation_ratings_evaluation_item_id", "evaluation_ratings", ["evaluation_item_id"])


def downgrade() -> None:
    op.drop_table("evaluation_ratings")
    op.drop_table("evaluation_items")
    op.drop_table("submissions")
    op.drop_table("campaigns")
    op.drop_column("assets", "source_ref")
    op.drop_column("assets", "source_type")
    op.drop_index("ix_projects_campaign_id", table_name="projects")
    op.drop_column("projects", "campaign_id")
    op.drop_column("users", "is_staff")

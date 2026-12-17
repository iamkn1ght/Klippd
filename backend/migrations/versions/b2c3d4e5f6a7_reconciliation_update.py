"""reconciliation update: account types, age, campaign brief fields, ledger, import jobs

Revision ID: b2c3d4e5f6a7
Revises: 9a1b2c3d4e5f
Create Date: 2026-12-13 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b2c3d4e5f6a7"
down_revision: Union[str, Sequence[str], None] = "9a1b2c3d4e5f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # identity
    op.add_column(
        "users",
        sa.Column("account_type", sa.String(length=20), nullable=False, server_default="creator"),
    )
    op.add_column("users", sa.Column("date_of_birth", sa.Date(), nullable=True))

    # assets: smaller working copy for analysis
    op.add_column("assets", sa.Column("proxy_asset_id", sa.String(length=36), nullable=True))

    # campaigns: fields from real briefs
    op.add_column("campaigns", sa.Column("marketplace", sa.String(length=120), nullable=True))
    op.add_column(
        "campaigns",
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
    )
    op.add_column("campaigns", sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("campaigns", sa.Column("budget_paid_pct", sa.Float(), nullable=True))
    op.add_column(
        "campaigns",
        sa.Column("allowed_formats_json", sa.Text(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column(
        "campaigns",
        sa.Column("disclosure_hashtags_json", sa.Text(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column(
        "campaigns",
        sa.Column("overlay_allowed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "campaigns",
        sa.Column("music_allowed", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "campaigns",
        sa.Column("story_allowed", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "campaigns",
        sa.Column("collab_allowed", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "campaigns",
        sa.Column("unique_per_account", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "campaigns",
        sa.Column("ai_no_training_required", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("campaigns", sa.Column("language", sa.String(length=40), nullable=True))
    op.add_column("campaigns", sa.Column("source_link", sa.String(length=1000), nullable=True))
    op.add_column("campaigns", sa.Column("theme_notes", sa.Text(), nullable=True))
    op.add_column(
        "campaigns",
        sa.Column("manual_checklist_json", sa.Text(), nullable=False, server_default=sa.text("'[]'")),
    )

    # clips and transcript detail
    op.add_column("clip_candidates", sa.Column("asset_id", sa.String(length=36), nullable=True))
    op.add_column(
        "transcript_segments",
        sa.Column("words_json", sa.Text(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column(
        "social_posts",
        sa.Column("post_options_json", sa.Text(), nullable=False, server_default=sa.text("'{}'")),
    )

    op.create_table(
        "campaign_assets",
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("campaign_id", sa.String(length=36), nullable=False),
        sa.Column("asset_type", sa.String(length=30), nullable=False),
        sa.Column("asset_id", sa.String(length=36), nullable=True),
        sa.Column("url", sa.String(length=1000), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["campaign_id"], ["campaigns.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_campaign_assets_workspace_id", "campaign_assets", ["workspace_id"])
    op.create_index("ix_campaign_assets_campaign_id", "campaign_assets", ["campaign_id"])

    op.create_table(
        "campaign_members",
        sa.Column("campaign_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["campaign_id"], ["campaigns.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("campaign_id", "user_id", name="uq_campaign_member"),
    )
    op.create_index("ix_campaign_members_campaign_id", "campaign_members", ["campaign_id"])
    op.create_index("ix_campaign_members_user_id", "campaign_members", ["user_id"])
    op.create_index("ix_campaign_members_workspace_id", "campaign_members", ["workspace_id"])

    op.create_table(
        "import_jobs",
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("created_by", sa.String(length=36), nullable=False),
        sa.Column("source_type", sa.String(length=20), nullable=False),
        sa.Column("source_file_id", sa.String(length=200), nullable=True),
        sa.Column("source_url", sa.String(length=1000), nullable=True),
        sa.Column("filename", sa.String(length=300), nullable=True),
        sa.Column("mime_type", sa.String(length=120), nullable=True),
        sa.Column("declared_size", sa.Integer(), nullable=True),
        sa.Column("bytes_done", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_import_jobs_workspace_id", "import_jobs", ["workspace_id"])
    op.create_index("ix_import_jobs_project_id", "import_jobs", ["project_id"])

    op.create_table(
        "usage_ledger",
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=True),
        sa.Column("job_id", sa.String(length=36), nullable=True),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("quantity", sa.Float(), nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=False),
        sa.Column("unit_cost", sa.Float(), nullable=True),
        sa.Column("estimated_cost", sa.Float(), nullable=True),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("metadata_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_usage_ledger_workspace_id", "usage_ledger", ["workspace_id"])
    op.create_index("ix_usage_ledger_project_id", "usage_ledger", ["project_id"])
    op.create_index("ix_usage_ledger_kind", "usage_ledger", ["kind"])


def downgrade() -> None:
    op.drop_table("usage_ledger")
    op.drop_table("import_jobs")
    op.drop_table("campaign_members")
    op.drop_table("campaign_assets")
    for column in ("post_options_json",):
        op.drop_column("social_posts", column)
    op.drop_column("transcript_segments", "words_json")
    op.drop_column("clip_candidates", "asset_id")
    for column in (
        "manual_checklist_json",
        "theme_notes",
        "source_link",
        "language",
        "ai_no_training_required",
        "unique_per_account",
        "collab_allowed",
        "story_allowed",
        "music_allowed",
        "overlay_allowed",
        "disclosure_hashtags_json",
        "allowed_formats_json",
        "budget_paid_pct",
        "ends_at",
        "status",
        "marketplace",
    ):
        op.drop_column("campaigns", column)
    op.drop_column("assets", "proxy_asset_id")
    op.drop_column("users", "date_of_birth")
    op.drop_column("users", "account_type")

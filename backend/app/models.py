"""SQLAlchemy models for Klippd.

Rules reflected here:
* every tenant-owned row carries ``workspace_id``;
* metrics are nullable: a missing value means "not available", never zero;
* approval, confirmation and audit rows are append-only;
* text and tokens are never exposed to the browser.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base, utcnow


def _uuid() -> str:
    return str(uuid.uuid4())


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class IdMixin:
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)


# --------------------------------------------------------------- identity
class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", nullable=False)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Staff users reach the /admin operations area. This is not a workspace role.
    is_staff: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # creator | campaign_owner. Kept for the planned two-sided product.
    account_type: Mapped[str] = mapped_column(String(20), default="creator", nullable=False)
    # Payout platforms require adults. Null means the user has not given it yet.
    date_of_birth: Mapped[date | None] = mapped_column(Date)

    memberships: Mapped[list["WorkspaceMember"]] = relationship(back_populates="user")


class Workspace(IdMixin, TimestampMixin, Base):
    __tablename__ = "workspaces"

    name: Mapped[str] = mapped_column(String(160), nullable=False)
    owner_user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)

    members: Mapped[list["WorkspaceMember"]] = relationship(
        back_populates="workspace", cascade="all, delete-orphan"
    )


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"
    __table_args__ = (UniqueConstraint("workspace_id", "user_id", name="uq_member_workspace_user"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(20), default="owner", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    workspace: Mapped[Workspace] = relationship(back_populates="members")
    user: Mapped[User] = relationship(back_populates="memberships")


# --------------------------------------------------------------- projects
class Project(IdMixin, TimestampMixin, Base):
    __tablename__ = "projects"

    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(40), default="draft", nullable=False, index=True)
    campaign_id: Mapped[str | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="SET NULL"), index=True
    )
    error_code: Mapped[str | None] = mapped_column(String(80))
    error_message: Mapped[str | None] = mapped_column(Text)
    settings_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set by staff when a takedown or safety review suspends the whole project.
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    suspension_reason: Mapped[str | None] = mapped_column(Text)

    assets: Mapped[list["Asset"]] = relationship(back_populates="project", cascade="all, delete-orphan")


class Asset(IdMixin, TimestampMixin, Base):
    __tablename__ = "assets"

    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    asset_type: Mapped[str] = mapped_column(String(30), nullable=False)  # source_video | rendered_clip | audio
    # upload | url | gdrive | youtube_ref
    source_type: Mapped[str] = mapped_column(String(20), default="upload", nullable=False)
    source_ref: Mapped[str | None] = mapped_column(String(1000))
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    original_filename: Mapped[str | None] = mapped_column(String(300))
    mime_type: Mapped[str | None] = mapped_column(String(120))
    file_size: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    frame_rate: Mapped[float | None] = mapped_column()
    video_codec: Mapped[str | None] = mapped_column(String(40))
    audio_codec: Mapped[str | None] = mapped_column(String(40))
    checksum: Mapped[str | None] = mapped_column(String(64), index=True)
    processing_status: Mapped[str] = mapped_column(String(30), default="pending", nullable=False)
    # A smaller copy used for analysis. The final render uses the original.
    proxy_asset_id: Mapped[str | None] = mapped_column(String(36))
    error_message: Mapped[str | None] = mapped_column(Text)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    project: Mapped[Project | None] = relationship(back_populates="assets")


class Upload(IdMixin, Base):
    __tablename__ = "uploads"

    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(300), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(120), nullable=False)
    declared_size: Mapped[int] = mapped_column(Integer, nullable=False)
    received_size: Mapped[int | None] = mapped_column(Integer)
    checksum: Mapped[str | None] = mapped_column(String(64))
    rights_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# --------------------------------------------------------------- campaigns
class Campaign(IdMixin, TimestampMixin, Base):
    """A campaign preset: the rules a clip must meet before a clipper posts it."""

    __tablename__ = "campaigns"

    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    platforms_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    rate_per_1k: Mapped[float | None] = mapped_column()
    min_payout: Mapped[float | None] = mapped_column()
    cap_per_clip: Mapped[float | None] = mapped_column()
    min_len_s: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    max_len_s: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    required_hashtags_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    required_caption_text: Mapped[str | None] = mapped_column(String(300))
    # Plain id: a foreign key here would create a table cycle (assets -> projects).
    overlay_asset_id: Mapped[str | None] = mapped_column(String(36))
    overlay_position: Mapped[str] = mapped_column(String(20), default="bottom-right", nullable=False)
    fan_page_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)

    # Fields added from real campaign briefs (reconciliation 2026-12-13).
    marketplace: Mapped[str | None] = mapped_column(String(120))
    # Stored lifecycle: active | locked | completed | archived.
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    budget_paid_pct: Mapped[float | None] = mapped_column()
    allowed_formats_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    disclosure_hashtags_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    # Briefs forbid extra logos. An overlay is off unless the brief allows it.
    overlay_allowed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    music_allowed: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    story_allowed: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    collab_allowed: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    unique_per_account: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ai_no_training_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    language: Mapped[str | None] = mapped_column(String(40))
    source_link: Mapped[str | None] = mapped_column(String(1000))
    theme_notes: Mapped[str | None] = mapped_column(Text)
    manual_checklist_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)


class CampaignAsset(IdMixin, TimestampMixin, Base):
    """A brief, source file or reference attached to a campaign (stage 2)."""

    __tablename__ = "campaign_assets"

    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    campaign_id: Mapped[str] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    asset_type: Mapped[str] = mapped_column(String(30), default="brief", nullable=False)
    asset_id: Mapped[str | None] = mapped_column(String(36))
    url: Mapped[str | None] = mapped_column(String(1000))
    title: Mapped[str | None] = mapped_column(String(200))
    notes: Mapped[str | None] = mapped_column(Text)


class CampaignMember(IdMixin, Base):
    """A clipper invited to a campaign (stage 2)."""

    __tablename__ = "campaign_members"
    __table_args__ = (UniqueConstraint("campaign_id", "user_id", name="uq_campaign_member"),)

    campaign_id: Mapped[str] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(20), default="clipper", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="invited", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# ------------------------------------------------------------------- jobs
class ProcessingJob(IdMixin, Base):
    __tablename__ = "processing_jobs"
    __table_args__ = (Index("ix_jobs_status_created", "status", "created_at"),)

    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="SET NULL"))
    job_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    progress: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(200), unique=True)
    input_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    output_json: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(String(80))
    error_message: Mapped[str | None] = mapped_column(Text)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ImportJob(IdMixin, TimestampMixin, Base):
    """One cloud or upload import. Keeps progress so a transfer can resume."""

    __tablename__ = "import_jobs"

    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    # gdrive | upload
    source_type: Mapped[str] = mapped_column(String(20), default="gdrive", nullable=False)
    source_file_id: Mapped[str | None] = mapped_column(String(200))
    source_url: Mapped[str | None] = mapped_column(String(1000))
    filename: Mapped[str | None] = mapped_column(String(300))
    mime_type: Mapped[str | None] = mapped_column(String(120))
    declared_size: Mapped[int | None] = mapped_column(Integer)
    bytes_done: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # pending | transferring | done | failed | cancelled
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(80))
    error_message: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UsageLedger(IdMixin, Base):
    """Append-only record of measured work. Pricing is set from this later."""

    __tablename__ = "usage_ledger"

    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), index=True
    )
    job_id: Mapped[str | None] = mapped_column(String(36))
    # source_minute | transcribe_minute | render_minute | storage_mb
    kind: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    quantity: Mapped[float] = mapped_column(nullable=False)
    unit: Mapped[str] = mapped_column(String(20), default="minute", nullable=False)
    unit_cost: Mapped[float | None] = mapped_column()
    estimated_cost: Mapped[float | None] = mapped_column()
    note: Mapped[str | None] = mapped_column(String(500))
    metadata_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# ------------------------------------------------------- transcripts / clips
class Transcript(IdMixin, Base):
    __tablename__ = "transcripts"

    asset_id: Mapped[str] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    language: Mapped[str | None] = mapped_column(String(20))
    full_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    provider: Mapped[str] = mapped_column(String(60), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    segments: Mapped[list["TranscriptSegment"]] = relationship(
        back_populates="transcript", cascade="all, delete-orphan", order_by="TranscriptSegment.start_ms"
    )


class TranscriptSegment(IdMixin, Base):
    __tablename__ = "transcript_segments"

    transcript_id: Mapped[str] = mapped_column(
        ForeignKey("transcripts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    start_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    end_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    speaker_id: Mapped[str | None] = mapped_column(String(40))
    confidence: Mapped[float | None] = mapped_column()
    # Word-level timing when the provider returns it: [{"word", "start_ms", "end_ms"}].
    words_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    transcript: Mapped[Transcript] = relationship(back_populates="segments")


class ClipCandidate(IdMixin, Base):
    __tablename__ = "clip_candidates"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    asset_id: Mapped[str | None] = mapped_column(String(36))
    start_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    end_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    transcript_excerpt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    score: Mapped[float] = mapped_column(default=0.0, nullable=False)
    rank: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="candidate", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Clip(IdMixin, TimestampMixin, Base):
    __tablename__ = "clips"

    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    candidate_id: Mapped[str | None] = mapped_column(ForeignKey("clip_candidates.id", ondelete="SET NULL"))
    asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="SET NULL"))
    rendered_asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    start_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    end_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    aspect_ratio: Mapped[str] = mapped_column(String(10), default="9:16", nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="candidate", nullable=False, index=True)
    current_version_id: Mapped[str | None] = mapped_column(String(36))
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_version_id: Mapped[str | None] = mapped_column(String(36))
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set by staff when a takedown or safety review suspends this clip.
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    suspension_reason: Mapped[str | None] = mapped_column(Text)

    versions: Mapped[list["EditVersion"]] = relationship(
        back_populates="clip", cascade="all, delete-orphan", order_by="EditVersion.version_number"
    )


class EditVersion(IdMixin, Base):
    __tablename__ = "edit_versions"

    clip_id: Mapped[str] = mapped_column(ForeignKey("clips.id", ondelete="CASCADE"), nullable=False, index=True)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    edit_config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    rendered_asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="SET NULL"))
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    clip: Mapped[Clip] = relationship(back_populates="versions")


class CaptionStyle(IdMixin, Base):
    __tablename__ = "caption_styles"

    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    style_config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class BrandKit(IdMixin, TimestampMixin, Base):
    __tablename__ = "brand_kits"

    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    brand_config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)


# --------------------------------------------------------------- social
class SocialPlatform(IdMixin, Base):
    __tablename__ = "social_platforms"

    key: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(80), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class SocialConnection(IdMixin, TimestampMixin, Base):
    __tablename__ = "social_connections"
    __table_args__ = (
        UniqueConstraint("workspace_id", "platform_key", "provider_account_id", name="uq_conn_account"),
    )

    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    connected_by_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    platform_key: Mapped[str] = mapped_column(String(40), nullable=False)
    provider_account_id: Mapped[str] = mapped_column(String(200), nullable=False)
    account_handle: Mapped[str | None] = mapped_column(String(200))
    account_display_name: Mapped[str | None] = mapped_column(String(200))
    account_type: Mapped[str | None] = mapped_column(String(80))
    encrypted_access_token: Mapped[str | None] = mapped_column(Text)
    encrypted_refresh_token: Mapped[str | None] = mapped_column(Text)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    granted_scopes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    connection_status: Mapped[str] = mapped_column(String(30), default="not_connected", nullable=False)
    last_successful_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(80))
    last_error_message: Mapped[str | None] = mapped_column(Text)
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    disconnected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider_metadata_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)


class OAuthState(IdMixin, Base):
    __tablename__ = "oauth_states"

    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    platform_key: Mapped[str] = mapped_column(String(40), nullable=False)
    code_verifier: Mapped[str | None] = mapped_column(String(200))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class SocialAccountSnapshot(IdMixin, Base):
    __tablename__ = "social_account_snapshots"

    social_connection_id: Mapped[str] = mapped_column(
        ForeignKey("social_connections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    follower_count: Mapped[int | None] = mapped_column(Integer)
    following_count: Mapped[int | None] = mapped_column(Integer)
    post_count: Mapped[int | None] = mapped_column(Integer)
    reach: Mapped[int | None] = mapped_column(Integer)
    impressions: Mapped[int | None] = mapped_column(Integer)
    views: Mapped[int | None] = mapped_column(Integer)
    likes: Mapped[int | None] = mapped_column(Integer)
    comments: Mapped[int | None] = mapped_column(Integer)
    shares: Mapped[int | None] = mapped_column(Integer)
    raw_metrics_json: Mapped[str | None] = mapped_column(Text)
    availability_metadata_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)


class SocialPost(IdMixin, TimestampMixin, Base):
    __tablename__ = "social_posts"
    __table_args__ = (UniqueConstraint("clip_id", "social_connection_id", "content_version_id", name="uq_post_per_destination"),)

    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    clip_id: Mapped[str] = mapped_column(ForeignKey("clips.id", ondelete="CASCADE"), nullable=False, index=True)
    social_connection_id: Mapped[str] = mapped_column(
        ForeignKey("social_connections.id", ondelete="CASCADE"), nullable=False
    )
    platform: Mapped[str] = mapped_column(String(40), nullable=False)
    platform_post_id: Mapped[str | None] = mapped_column(String(200))
    platform_post_url: Mapped[str | None] = mapped_column(String(500))
    post_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    hashtags_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    # Typed options a platform accepts (privacy, allowed comments, disclosure...).
    post_options_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    media_asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="SET NULL"))
    content_version_id: Mapped[str | None] = mapped_column(String(36))
    publish_mode: Mapped[str] = mapped_column(String(30), default="direct", nullable=False)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_by_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(30), default="draft", nullable=False, index=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(80))
    last_error_message: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    provider_response_metadata_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)


class SocialPostMetric(IdMixin, Base):
    __tablename__ = "social_post_metrics"

    social_post_id: Mapped[str] = mapped_column(
        ForeignKey("social_posts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    views: Mapped[int | None] = mapped_column(Integer)
    reach: Mapped[int | None] = mapped_column(Integer)
    impressions: Mapped[int | None] = mapped_column(Integer)
    likes: Mapped[int | None] = mapped_column(Integer)
    comments: Mapped[int | None] = mapped_column(Integer)
    shares: Mapped[int | None] = mapped_column(Integer)
    saves: Mapped[int | None] = mapped_column(Integer)
    clicks: Mapped[int | None] = mapped_column(Integer)
    average_watch_time_ms: Mapped[int | None] = mapped_column(Integer)
    total_watch_time_ms: Mapped[int | None] = mapped_column(Integer)
    completion_rate: Mapped[float | None] = mapped_column()
    engagement_rate: Mapped[float | None] = mapped_column()
    raw_metrics_json: Mapped[str | None] = mapped_column(Text)
    availability_metadata_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)


class SocialPublishJob(IdMixin, Base):
    __tablename__ = "social_publish_jobs"

    social_post_id: Mapped[str] = mapped_column(
        ForeignKey("social_posts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(120), nullable=False)
    provider_request_id: Mapped[str | None] = mapped_column(String(200))
    last_error_code: Mapped[str | None] = mapped_column(String(80))
    last_error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class SocialSyncJob(IdMixin, Base):
    __tablename__ = "social_sync_jobs"

    social_connection_id: Mapped[str] = mapped_column(
        ForeignKey("social_connections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    social_post_id: Mapped[str | None] = mapped_column(ForeignKey("social_posts.id", ondelete="CASCADE"))
    sync_type: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(80))
    last_error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# ------------------------------------------------------- approval / audit
class ApprovalRecord(IdMixin, Base):
    __tablename__ = "approval_records"

    clip_id: Mapped[str] = mapped_column(ForeignKey("clips.id", ondelete="CASCADE"), nullable=False, index=True)
    content_version_id: Mapped[str | None] = mapped_column(String(36))
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    actor_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class PublishConfirmation(IdMixin, Base):
    __tablename__ = "publish_confirmations"

    social_post_id: Mapped[str] = mapped_column(
        ForeignKey("social_posts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    actor_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    confirmed_content_version_id: Mapped[str | None] = mapped_column(String(36))
    confirmed_post_text: Mapped[str] = mapped_column(Text, nullable=False)
    confirmed_destination_account_id: Mapped[str] = mapped_column(String(36), nullable=False)
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    confirmation_method: Mapped[str] = mapped_column(String(40), default="explicit", nullable=False)


class WorkerHeartbeat(IdMixin, Base):
    """Liveness record written by each worker process."""

    __tablename__ = "worker_heartbeats"

    worker_name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    processed_jobs: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


# -------------------------------------------------------------- submissions
class Submission(IdMixin, TimestampMixin, Base):
    """One post a clipper made for a campaign, with the earnings it may pay."""

    __tablename__ = "submissions"
    __table_args__ = (
        UniqueConstraint("workspace_id", "post_url", name="uq_submissions_workspace_post_url"),
    )

    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    clip_id: Mapped[str] = mapped_column(ForeignKey("clips.id", ondelete="CASCADE"), nullable=False, index=True)
    campaign_id: Mapped[str | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="SET NULL"), index=True
    )
    platform: Mapped[str] = mapped_column(String(40), nullable=False)
    post_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="pending", nullable=False)
    rejection_reason: Mapped[str | None] = mapped_column(String(500))
    views: Mapped[int | None] = mapped_column(Integer)
    estimated_earnings: Mapped[float | None] = mapped_column()


# ---------------------------------------------------------------- evaluation
class EvaluationItem(IdMixin, TimestampMixin, Base):
    """A licensed source video in the clip-quality evaluation set."""

    __tablename__ = "evaluation_items"

    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(1000))
    licensed_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)


class EvaluationRating(IdMixin, Base):
    __tablename__ = "evaluation_ratings"

    evaluation_item_id: Mapped[str] = mapped_column(
        ForeignKey("evaluation_items.id", ondelete="CASCADE"), nullable=False, index=True
    )
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    clip_id: Mapped[str | None] = mapped_column(ForeignKey("clips.id", ondelete="SET NULL"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    usable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ContactRequest(IdMixin, TimestampMixin, Base):
    """Public contact, privacy or takedown request. Never exposes reply contact publicly."""

    __tablename__ = "contact_requests"

    reference: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    request_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), default="new", nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    reply_contact: Mapped[str] = mapped_column(String(320), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    content_ref: Mapped[str | None] = mapped_column(String(1000))
    content_relationship: Mapped[str | None] = mapped_column("relationship", Text)
    good_faith: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    signature: Mapped[str | None] = mapped_column(String(200))
    handled_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    staff_notes: Mapped[str | None] = mapped_column(Text)
    resolution_note: Mapped[str | None] = mapped_column(Text)

    events: Mapped[list["ContactRequestEvent"]] = relationship(
        back_populates="request", cascade="all, delete-orphan", order_by="ContactRequestEvent.created_at"
    )


class ContactRequestEvent(IdMixin, Base):
    __tablename__ = "contact_request_events"

    request_id: Mapped[str] = mapped_column(
        ForeignKey("contact_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    actor_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    details_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    request: Mapped[ContactRequest] = relationship(back_populates="events")


class Review(IdMixin, TimestampMixin, Base):
    """A user review. Only approved rows that consent to publish are public."""

    __tablename__ = "reviews"
    __table_args__ = (UniqueConstraint("user_id", name="uq_reviews_user"),)

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    descriptor: Mapped[str | None] = mapped_column(String(120))
    rating: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    consent_publish: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    consent_show_name: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # pending | approved | rejected
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    decided_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(IdMixin, Base):
    __tablename__ = "audit_logs"

    # Null for staff decisions on global records such as reviews.
    workspace_id: Mapped[str | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True
    )
    actor_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(60), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(36))
    metadata_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    ip_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

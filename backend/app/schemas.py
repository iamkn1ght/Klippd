"""Request and response models."""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator


class ApiModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


def _loads(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


# ------------------------------------------------------------------ identity
class SignUpIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=200)
    # Optional: the form now asks for email and password only. The server derives a name.
    display_name: str | None = Field(default=None, max_length=120)
    workspace_name: str | None = Field(default=None, max_length=160)
    account_type: Literal["creator", "campaign_owner"] = "creator"
    # Required before a payout route. Optional here so old clients keep working.
    date_of_birth: date | None = None


class SignInIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class UserOut(ApiModel):
    id: str
    email: str
    display_name: str
    timezone: str
    is_staff: bool = False
    account_type: str = "creator"
    date_of_birth: date | None = None
    created_at: datetime


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class WorkspaceOut(ApiModel):
    id: str
    name: str
    owner_user_id: str
    created_at: datetime


class MemberOut(ApiModel):
    id: str
    user_id: str
    role: str
    created_at: datetime


class WorkspaceCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)


class ProfilePatchIn(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    timezone: str | None = Field(default=None, max_length=64)


class ConfirmIn(BaseModel):
    """Explicit confirmation for a destructive action."""

    confirm: bool = True

    @field_validator("confirm")
    @classmethod
    def _confirm(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Confirm the action explicitly.")
        return value


class DeleteAccountIn(BaseModel):
    password: str = Field(min_length=1, max_length=200)
    confirm: bool = True

    @field_validator("confirm")
    @classmethod
    def _confirm(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Confirm the account deletion explicitly.")
        return value


# ------------------------------------------------------------------ projects
class ProjectCreateIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    campaign_id: str | None = Field(default=None, max_length=36)


class ProjectSettingsIn(BaseModel):
    target_clips: int = Field(default=8, ge=5, le=50)
    min_clip_seconds: int = Field(default=15, ge=5, le=300)
    max_clip_seconds: int = Field(default=60, ge=3, le=600)
    aspect_ratio: Literal["9:16", "1:1", "16:9", "4:5"] = "9:16"
    caption_style: str = Field(default="default", max_length=60)
    # Optional time range in the source. Null means use the whole video.
    source_start_seconds: int | None = Field(default=None, ge=0, le=86400)
    source_end_seconds: int | None = Field(default=None, ge=1, le=86400)

    @field_validator("max_clip_seconds")
    @classmethod
    def _max_gt_min(cls, value: int, info):
        minimum = info.data.get("min_clip_seconds", 15)
        if value <= minimum:
            raise ValueError("max_clip_seconds must be greater than min_clip_seconds.")
        return value

    @field_validator("source_end_seconds")
    @classmethod
    def _range_ok(cls, value: int | None, info):
        start = info.data.get("source_start_seconds")
        if value is not None and start is not None and value <= start:
            raise ValueError("source_end_seconds must be greater than source_start_seconds.")
        return value


class ProjectPatchIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    campaign_id: str | None = Field(default=None, max_length=36)
    settings: ProjectSettingsIn | None = None


class ProjectOut(ApiModel):
    id: str
    workspace_id: str
    title: str
    description: str | None
    status: str
    campaign_id: str | None = None
    error_code: str | None
    error_message: str | None
    settings: dict[str, Any] = {}
    suspended_at: datetime | None = None
    suspension_reason: str | None = None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, row) -> "ProjectOut":
        return cls(
            id=row.id,
            workspace_id=row.workspace_id,
            title=row.title,
            description=row.description,
            status=row.status,
            campaign_id=row.campaign_id,
            error_code=row.error_code,
            error_message=row.error_message,
            settings=_loads(row.settings_json, {}),
            suspended_at=getattr(row, "suspended_at", None),
            suspension_reason=getattr(row, "suspension_reason", None),
            created_at=row.created_at,
            updated_at=row.updated_at,
        )


class ProjectListOut(BaseModel):
    items: list[ProjectOut]
    total: int
    limit: int
    offset: int


# ------------------------------------------------------------------- import
class ImportUrlIn(BaseModel):
    url: str = Field(min_length=8, max_length=1000)
    rights_confirmed: bool

    @field_validator("rights_confirmed")
    @classmethod
    def _rights(cls, value: bool) -> bool:
        if not value:
            raise ValueError("You must confirm that you have permission to use this video.")
        return value


class YoutubeRefIn(BaseModel):
    url: str = Field(min_length=8, max_length=1000)


class ChapterOut(BaseModel):
    start_seconds: int
    title: str


class YoutubeRefOut(BaseModel):
    video_id: str
    title: str
    channel_title: str | None = None
    description: str | None = None
    thumbnail_url: str | None = None
    duration_seconds: int | None = None
    chapters: list[ChapterOut] = Field(default_factory=list)
    note: str | None = None


# -------------------------------------------------------------------- assets
class UploadInitIn(BaseModel):
    filename: str = Field(min_length=1, max_length=300)
    mime_type: str = Field(min_length=1, max_length=120)
    size: int = Field(gt=0)
    rights_confirmed: bool

    @field_validator("rights_confirmed")
    @classmethod
    def _rights(cls, value: bool) -> bool:
        if not value:
            raise ValueError("You must confirm that you own or are authorized to use this video.")
        return value


class UploadOut(BaseModel):
    upload_id: str
    upload_url: str
    expires_at: datetime
    max_bytes: int


class AssetOut(ApiModel):
    id: str
    workspace_id: str
    project_id: str | None
    asset_type: str
    original_filename: str | None
    mime_type: str | None
    file_size: int | None
    duration_ms: int | None
    width: int | None
    height: int | None
    frame_rate: float | None
    video_codec: str | None
    audio_codec: str | None
    checksum: str | None
    processing_status: str
    created_at: datetime


class AssetDownloadOut(BaseModel):
    url: str
    expires_at: datetime


# --------------------------------------------------------------------- clips
class CandidateOut(ApiModel):
    id: str
    start_ms: int
    end_ms: int
    title: str
    rationale: str
    transcript_excerpt: str
    score: float
    rank: int
    status: str


class ClipOut(ApiModel):
    id: str
    workspace_id: str
    project_id: str
    title: str
    start_ms: int
    end_ms: int
    duration_ms: int
    aspect_ratio: str
    status: str
    current_version_id: str | None
    approved_by: str | None
    approved_at: datetime | None
    approved_version_id: str | None
    rendered_asset_id: str | None
    error_message: str | None
    suspended_at: datetime | None = None
    suspension_reason: str | None = None
    created_at: datetime
    updated_at: datetime


class ClipPatchIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, ge=0)
    aspect_ratio: Literal["9:16", "1:1", "16:9", "4:5"] | None = None
    caption_style: str | None = Field(default=None, max_length=60)
    crop_x: int | None = Field(default=None, ge=0)


class RejectIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class ApproveIn(BaseModel):
    confirm: bool = True
    note: str | None = Field(default=None, max_length=500)

    @field_validator("confirm")
    @classmethod
    def _confirm(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Approval must be confirmed explicitly.")
        return value


class BulkClipActionIn(BaseModel):
    clip_ids: list[str] = Field(min_length=1, max_length=50)


class JobOut(ApiModel):
    id: str
    job_type: str
    status: str
    progress: int
    attempt_count: int
    error_code: str | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class TranscriptSegmentIn(BaseModel):
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    text: str = Field(min_length=1, max_length=2000)

    @field_validator("end_ms")
    @classmethod
    def _end_after_start(cls, value: int, info):
        start = info.data.get("start_ms", 0)
        if value <= start:
            raise ValueError("end_ms must be greater than start_ms.")
        return value


class TranscriptIn(BaseModel):
    """A transcript supplied by the user, with real timings."""

    segments: list[TranscriptSegmentIn] = Field(min_length=1, max_length=5000)
    language: str | None = Field(default=None, max_length=20)


class TranscriptOut(BaseModel):
    id: str
    provider: str
    language: str | None
    status: str
    segments: list[TranscriptSegmentIn]


class ProcessingOut(BaseModel):
    project_id: str
    status: str
    stages: list[JobOut]
    error_code: str | None
    error_message: str | None
    auto_delete_source_after_export: bool = True


# -------------------------------------------------------------------- social
class SocialConnectionOut(BaseModel):
    id: str
    platform_key: str
    account_handle: str | None
    account_display_name: str | None
    account_type: str | None
    connection_status: str
    granted_scopes: list[str]
    connected_at: datetime | None
    last_successful_sync_at: datetime | None
    last_error_code: str | None
    last_error_message: str | None
    capabilities: dict[str, Any]
    token_expires_at: datetime | None


class AuthorizeOut(BaseModel):
    authorization_url: str


class PlatformStatusOut(BaseModel):
    key: str
    display_name: str
    configured: bool
    setup_message: str | None
    capabilities: dict[str, Any]


class PublishPreviewIn(BaseModel):
    connection_id: str
    post_text: str = Field(default="", max_length=2200)
    hashtags: list[str] = Field(default_factory=list, max_length=30)
    publish_mode: str | None = Field(default=None, max_length=30)


class PublishPreviewOut(BaseModel):
    clip_id: str
    connection_id: str
    platform: str
    content_version_id: str | None
    clip_title: str
    duration_ms: int
    post_text: str
    hashtags: list[str]
    publish_mode: str
    publish_modes: list[str] = Field(default_factory=list)
    supports_scheduling: bool
    warnings: list[str] = Field(default_factory=list)
    character_limit: int | None = None
    characters_used: int = 0
    # Internal TikTok fields. Present only when the composer feature flag is on.
    composer_fields: dict[str, Any] | None = None


class PublishConfirmIn(BaseModel):
    connection_id: str
    post_text: str = Field(default="", max_length=2200)
    hashtags: list[str] = Field(default_factory=list, max_length=30)
    scheduled_at: datetime | None = None
    publish_mode: str | None = Field(default=None, max_length=30)
    post_options: dict[str, Any] | None = None
    confirm: bool = True

    @field_validator("confirm")
    @classmethod
    def _confirm(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Publishing must be confirmed explicitly.")
        return value


class ResolveOutcomeIn(BaseModel):
    """A person checked the platform and states what is true."""

    published: bool
    platform_post_id: str | None = Field(default=None, max_length=200)
    post_url: str | None = Field(default=None, max_length=500)
    confirm: bool = True

    @field_validator("confirm")
    @classmethod
    def _confirm(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Confirm the outcome explicitly.")
        return value


class SocialPostOut(ApiModel):
    id: str
    clip_id: str
    social_connection_id: str
    platform: str
    platform_post_id: str | None
    platform_post_url: str | None
    post_text: str
    hashtags: list[str] = []
    publish_mode: str
    scheduled_at: datetime | None
    status: str
    submitted_at: datetime | None
    published_at: datetime | None
    last_status_checked_at: datetime | None
    last_error_code: str | None
    last_error_message: str | None
    created_at: datetime

    @classmethod
    def from_row(cls, row) -> "SocialPostOut":
        return cls(
            id=row.id,
            clip_id=row.clip_id,
            social_connection_id=row.social_connection_id,
            platform=row.platform,
            platform_post_id=row.platform_post_id,
            platform_post_url=row.platform_post_url,
            post_text=row.post_text,
            hashtags=_loads(row.hashtags_json, []),
            publish_mode=row.publish_mode,
            scheduled_at=row.scheduled_at,
            status=row.status,
            submitted_at=row.submitted_at,
            published_at=row.published_at,
            last_status_checked_at=row.last_status_checked_at,
            last_error_code=row.last_error_code,
            last_error_message=row.last_error_message,
            created_at=row.created_at,
        )


# ---------------------------------------------------------------- campaigns
class CampaignIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    platforms: list[str] = Field(default_factory=list, max_length=10)
    rate_per_1k: float | None = Field(default=None, ge=0)
    min_payout: float | None = Field(default=None, ge=0)
    cap_per_clip: float | None = Field(default=None, ge=0)
    min_len_s: int = Field(default=15, ge=3, le=600)
    max_len_s: int = Field(default=60, ge=4, le=600)
    required_hashtags: list[str] = Field(default_factory=list, max_length=30)
    required_caption_text: str | None = Field(default=None, max_length=300)
    overlay_asset_id: str | None = Field(default=None, max_length=36)
    overlay_position: str = Field(default="bottom-right", max_length=20)
    fan_page_required: bool = False
    notes: str | None = Field(default=None, max_length=4000)
    # Brief fields added 2026-12-13.
    marketplace: str | None = Field(default=None, max_length=120)
    status: Literal["active", "locked", "completed", "archived"] = "active"
    ends_at: datetime | None = None
    budget_paid_pct: float | None = Field(default=None, ge=0, le=100)
    allowed_formats: list[str] = Field(default_factory=list, max_length=10)
    disclosure_hashtags: list[str] = Field(default_factory=list, max_length=30)
    overlay_allowed: bool = False
    music_allowed: bool = True
    story_allowed: bool = True
    collab_allowed: bool = True
    unique_per_account: bool = False
    ai_no_training_required: bool = False
    language: str | None = Field(default=None, max_length=40)
    source_link: str | None = Field(default=None, max_length=1000)
    theme_notes: str | None = Field(default=None, max_length=4000)
    manual_checklist: list[str] = Field(default_factory=list, max_length=30)

    @field_validator("max_len_s")
    @classmethod
    def _max_gt_min(cls, value: int, info):
        minimum = info.data.get("min_len_s", 15)
        if value <= minimum:
            raise ValueError("max_len_s must be greater than min_len_s.")
        return value


class CampaignOut(BaseModel):
    id: str
    workspace_id: str
    name: str
    platforms: list[str]
    rate_per_1k: float | None
    min_payout: float | None
    cap_per_clip: float | None
    min_len_s: int
    max_len_s: int
    required_hashtags: list[str]
    required_caption_text: str | None
    overlay_asset_id: str | None
    overlay_position: str
    fan_page_required: bool
    notes: str | None
    marketplace: str | None = None
    status: str = "active"
    effective_status: str = "live"
    ends_at: datetime | None = None
    budget_paid_pct: float | None = None
    allowed_formats: list[str] = []
    disclosure_hashtags: list[str] = []
    overlay_allowed: bool = False
    music_allowed: bool = True
    story_allowed: bool = True
    collab_allowed: bool = True
    unique_per_account: bool = False
    ai_no_training_required: bool = False
    language: str | None = None
    source_link: str | None = None
    theme_notes: str | None = None
    manual_checklist: list[str] = []
    created_at: datetime

    @classmethod
    def from_row(cls, row) -> "CampaignOut":
        return cls(
            id=row.id,
            workspace_id=row.workspace_id,
            name=row.name,
            platforms=_loads(row.platforms_json, []),
            rate_per_1k=row.rate_per_1k,
            min_payout=row.min_payout,
            cap_per_clip=row.cap_per_clip,
            min_len_s=row.min_len_s,
            max_len_s=row.max_len_s,
            required_hashtags=_loads(row.required_hashtags_json, []),
            required_caption_text=row.required_caption_text,
            overlay_asset_id=row.overlay_asset_id,
            overlay_position=row.overlay_position,
            fan_page_required=row.fan_page_required,
            notes=row.notes,
            marketplace=row.marketplace,
            status=row.status or "active",
            effective_status=campaign_effective_status(row),
            ends_at=row.ends_at,
            budget_paid_pct=row.budget_paid_pct,
            allowed_formats=_loads(row.allowed_formats_json, []),
            disclosure_hashtags=_loads(row.disclosure_hashtags_json, []),
            overlay_allowed=bool(row.overlay_allowed),
            music_allowed=bool(row.music_allowed),
            story_allowed=bool(row.story_allowed),
            collab_allowed=bool(row.collab_allowed),
            unique_per_account=bool(row.unique_per_account),
            ai_no_training_required=bool(row.ai_no_training_required),
            language=row.language,
            source_link=row.source_link,
            theme_notes=row.theme_notes,
            manual_checklist=_loads(row.manual_checklist_json, []),
            created_at=row.created_at,
        )


def campaign_effective_status(row) -> str:
    """Derive the live lifecycle state from the stored status and the end date."""
    from .db import to_utc, utcnow

    stored = getattr(row, "status", None) or "active"
    if stored in {"completed", "archived"}:
        return stored
    ends_at = to_utc(getattr(row, "ends_at", None))
    if ends_at is not None and ends_at <= utcnow():
        return "in_review"
    if stored == "locked":
        return "locked"
    return "live"


class RequirementCheck(BaseModel):
    rule: str
    passed: bool | None
    detail: str
    # auto: Klippd checked it. confirm: a person must confirm. cannot: no tool can check it.
    kind: Literal["auto", "confirm", "cannot"] = "auto"


class RequirementsOut(BaseModel):
    campaign: CampaignOut | None
    checks: list[RequirementCheck]
    failed: int
    warnings: list[str] = Field(default_factory=list)
    ranking_hints: list[str] = Field(default_factory=list)
    campaign_status: str | None = None
    duplicate_warnings: list[str] = Field(default_factory=list)


class BriefTextIn(BaseModel):
    text: str = Field(min_length=10, max_length=20000)


class BriefRuleOut(BaseModel):
    rule: str
    value: Any
    needs_confirmation: bool = True
    source: str | None = None


class BriefDraftOut(BaseModel):
    rules: list[BriefRuleOut]
    unclear: list[str] = Field(default_factory=list)
    note: str


# --------------------------------------------------------------- submissions
class SubmissionIn(BaseModel):
    clip_id: str = Field(min_length=1, max_length=36)
    campaign_id: str | None = Field(default=None, max_length=36)
    platform: str = Field(min_length=1, max_length=40)
    post_url: str = Field(min_length=4, max_length=1000)
    status: Literal["pending", "approved", "rejected"] = "pending"
    rejection_reason: str | None = Field(default=None, max_length=500)
    views: int | None = Field(default=None, ge=0)


class SubmissionPatchIn(BaseModel):
    status: Literal["pending", "approved", "rejected"] | None = None
    rejection_reason: str | None = Field(default=None, max_length=500)
    views: int | None = Field(default=None, ge=0)


class SubmissionOut(BaseModel):
    id: str
    clip_id: str
    clip_title: str | None = None
    campaign_id: str | None
    campaign_name: str | None = None
    platform: str
    post_url: str
    status: str
    rejection_reason: str | None
    views: int | None
    estimated_earnings: float | None
    created_at: datetime


class EarningsOut(BaseModel):
    total_estimated: float | None
    pending: float | None
    submissions: int
    by_campaign: list[dict[str, Any]]
    by_clip: list[dict[str, Any]]
    rejection_reasons: list[dict[str, Any]]
    near_minimum: list[dict[str, Any]]
    note: str | None = None
    # Last 7 days, estimated. Null when no rate is set.
    week_total: float | None = None
    best_clip: dict[str, Any] | None = None
    # Clips with more than one post. Check the campaign rule on one post per account.
    duplicates: list[dict[str, Any]] = Field(default_factory=list)


# ---------------------------------------------------------------- evaluation
class EvaluationItemIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    source_url: str | None = Field(default=None, max_length=1000)
    licensed_confirmed: bool = False
    notes: str | None = Field(default=None, max_length=4000)


class EvaluationRatingIn(BaseModel):
    usable: bool
    clip_id: str | None = Field(default=None, max_length=36)
    note: str | None = Field(default=None, max_length=500)


class EvaluationItemOut(BaseModel):
    id: str
    title: str
    source_url: str | None
    licensed_confirmed: bool
    notes: str | None
    ratings: int
    usable: int
    usable_percent: float | None
    created_at: datetime


class EvaluationSummaryOut(BaseModel):
    items: int
    rated_items: int
    clips_rated: int
    usable: int
    not_usable: int
    usable_percent: float | None


# ----------------------------------------------------------------- analytics
class MetricSet(BaseModel):
    """Nullable metrics. ``null`` means the platform does not expose it."""

    views: int | None = None
    reach: int | None = None
    impressions: int | None = None
    likes: int | None = None
    comments: int | None = None
    shares: int | None = None
    saves: int | None = None
    clicks: int | None = None
    average_watch_time_ms: int | None = None
    total_watch_time_ms: int | None = None
    completion_rate: float | None = None
    engagement_rate: float | None = None


class PostMetricsOut(BaseModel):
    social_post_id: str
    captured_at: datetime | None
    metrics: MetricSet
    unavailable: list[str]
    raw_available: bool


class AccountAnalyticsOut(BaseModel):
    connection_id: str
    platform: str
    account_handle: str | None
    current_followers: int | None
    follower_change: int | None
    range_start: datetime | None
    range_end: datetime | None
    series: list[dict[str, Any]]
    last_successful_sync_at: datetime | None
    stale: bool


# ------------------------------------------------------------- contact
class ContactRequestIn(BaseModel):
    type: Literal["takedown", "privacy", "general"]
    name: str = Field(min_length=1, max_length=120)
    reply_contact: str = Field(min_length=3, max_length=320)
    description: str = Field(min_length=10, max_length=5000)
    content_link_or_clip_id: str | None = Field(default=None, max_length=1000)
    relationship: str | None = Field(default=None, max_length=2000)
    good_faith: bool = False
    signature: str | None = Field(default=None, max_length=200)
    website: str = Field(default="", max_length=200)  # honeypot field
    turnstile_token: str | None = Field(default=None, max_length=4096)

    @field_validator("name", "reply_contact", "description", "content_link_or_clip_id", "relationship", "signature")
    @classmethod
    def _strip_text(cls, value):
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("reply_contact")
    @classmethod
    def _contact_format(cls, value: str) -> str:
        cleaned = value.strip()
        if "@" in cleaned:
            local, _, domain = cleaned.partition("@")
            if not local or "." not in domain or " " in cleaned:
                raise ValueError("Enter a valid email address or phone number.")
            return cleaned
        digits = "".join(ch for ch in cleaned if ch.isdigit())
        if not 7 <= len(digits) <= 20:
            raise ValueError("Enter a valid email address or phone number.")
        return cleaned

    @field_validator("signature")
    @classmethod
    def _takedown_signature(cls, value, info):
        if info.data.get("type") == "takedown" and not (value or "").strip():
            raise ValueError("A typed signature is required for a takedown request.")
        return value

    @field_validator("relationship")
    @classmethod
    def _takedown_relationship(cls, value, info):
        if info.data.get("type") == "takedown" and not (value or "").strip():
            raise ValueError("Describe your relationship to the content for a takedown request.")
        return value

    @field_validator("good_faith")
    @classmethod
    def _takedown_good_faith(cls, value, info):
        if info.data.get("type") == "takedown" and not value:
            raise ValueError("Confirm the good-faith statement for a takedown request.")
        return value

    @model_validator(mode="after")
    def _takedown_required(self):
        if self.type == "takedown":
            if not (self.content_link_or_clip_id or "").strip():
                raise ValueError("A content link or clip id is required for a takedown request.")
            if not (self.relationship or "").strip():
                raise ValueError("Describe your relationship to the content for a takedown request.")
            if not self.good_faith:
                raise ValueError("Confirm the good-faith statement for a takedown request.")
            if not (self.signature or "").strip():
                raise ValueError("A typed signature is required for a takedown request.")
        return self


class ContactCreatedOut(BaseModel):
    reference: str
    type: str
    status: str
    next_steps: list[str]
    privacy_tools_url: str | None = None


class ContactLookupIn(BaseModel):
    reference: str = Field(min_length=4, max_length=40)
    reply_contact: str = Field(min_length=3, max_length=320)

    @field_validator("reference", "reply_contact")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()


class ContactStatusOut(BaseModel):
    status: str
    resolution_note: str | None


class ContactEventOut(BaseModel):
    id: str
    action: str
    actor_user_id: str | None
    actor_name: str | None = None
    details: dict[str, Any] = {}
    created_at: datetime


class AdminContactOut(BaseModel):
    id: str
    reference: str
    type: str
    status: str
    name: str
    reply_contact: str
    description: str
    content_link_or_clip_id: str | None
    relationship: str | None
    good_faith: bool
    signature: str | None
    handled_by: str | None
    handled_by_name: str | None = None
    staff_notes: str | None
    resolution_note: str | None
    created_at: datetime
    updated_at: datetime
    events: list[ContactEventOut] = Field(default_factory=list)


class AdminContactPatchIn(BaseModel):
    status: Literal["new", "in_review", "actioned", "rejected", "closed"] | None = None
    staff_notes: str | None = Field(default=None, max_length=5000)
    resolution_note: str | None = Field(default=None, max_length=5000)


class SuspendTargetIn(BaseModel):
    target_type: Literal["clip", "project"]
    target_id: str = Field(min_length=1, max_length=36)
    reason: str = Field(min_length=2, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _strip_reason(cls, value: str) -> str:
        return value.strip()


class ReverseSuspensionIn(BaseModel):
    target_type: Literal["clip", "project"]
    target_id: str = Field(min_length=1, max_length=36)
    reason: str | None = Field(default=None, max_length=1000)


class SuspensionOut(BaseModel):
    target_type: str
    target_id: str
    suspended: bool
    suspended_at: datetime | None = None
    reason: str | None = None


# --------------------------------------------------------------------- admin
class StaffMediaAccessIn(BaseModel):
    reason: str = Field(min_length=2, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _strip_reason(cls, value: str) -> str:
        return value.strip()


class StaffMediaAccessOut(BaseModel):
    asset_id: str
    url: str
    expires_at: datetime
    reason: str


class AdminStaffMediaAccessOut(BaseModel):
    id: str
    actor_user_id: str | None
    actor_name: str | None = None
    asset_id: str | None
    workspace_id: str | None
    reason: str | None
    created_at: datetime


class StaffPatchIn(BaseModel):
    is_staff: bool


class AdminUserOut(BaseModel):
    id: str
    email: str
    display_name: str
    is_staff: bool
    deleted_at: datetime | None
    created_at: datetime
    workspaces: int


class AdminJobOut(BaseModel):
    id: str
    workspace_id: str
    workspace_name: str | None = None
    project_id: str | None
    job_type: str
    status: str
    attempt_count: int
    error_code: str | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None


# -------------------------------------------------------------------- reviews
class ReviewIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    descriptor: str | None = Field(default=None, max_length=120)
    rating: int | None = Field(default=None, ge=1, le=5)
    text: str = Field(min_length=10, max_length=1500)
    consent_publish: bool
    consent_show_name: bool = False

    @field_validator("name", "descriptor", "text")
    @classmethod
    def _clean(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = "".join(ch for ch in value if ch == "\n" or ord(ch) >= 32).strip()
        if not cleaned:
            raise ValueError("This field cannot be blank.")
        return cleaned


class ReviewOut(BaseModel):
    id: str
    name: str
    descriptor: str | None
    rating: int | None
    text: str
    consent_publish: bool
    consent_show_name: bool
    status: str
    created_at: datetime
    updated_at: datetime


class ReviewMineOut(BaseModel):
    eligible: bool
    review: ReviewOut | None = None


class PublicReviewOut(BaseModel):
    id: str
    name: str | None
    descriptor: str | None
    rating: int | None
    text: str
    created_at: datetime


class AdminReviewOut(ReviewOut):
    user_id: str
    user_email: str | None = None
    decided_by: str | None = None
    decided_by_name: str | None = None
    decided_at: datetime | None = None


class AdminReviewPatchIn(BaseModel):
    status: Literal["approved", "rejected"]


class OverviewOut(BaseModel):
    range_start: datetime | None
    range_end: datetime | None
    total_posts: int
    published_posts: int
    total_views: int | None
    total_likes: int | None
    total_comments: int | None
    total_shares: int | None
    accounts: int
    connections_needing_attention: int
    metrics_available: list[str]
    unavailable_notes: list[str]

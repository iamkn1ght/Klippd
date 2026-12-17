"""String constants for state machines and fixed values.

The database stores plain strings so that the schema works on SQLite and
PostgreSQL without enum migrations. Every transition rule lives here.
"""

# --- Project states -------------------------------------------------------
PROJECT_DRAFT = "draft"
PROJECT_IMPORTING = "importing"
PROJECT_QUEUED = "queued"
PROJECT_ANALYSING = "analysing"
PROJECT_GENERATING = "generating_clips"
PROJECT_READY_FOR_REVIEW = "ready_for_review"
PROJECT_PARTIALLY_APPROVED = "partially_approved"
PROJECT_APPROVED = "approved"
PROJECT_PUBLISHING = "publishing"
PROJECT_PUBLISHED = "published"
PROJECT_COMPLETED = "completed"
PROJECT_FAILED = "failed"
PROJECT_ARCHIVED = "archived"

PROJECT_STATES = [
    PROJECT_DRAFT,
    PROJECT_IMPORTING,
    PROJECT_QUEUED,
    PROJECT_ANALYSING,
    PROJECT_GENERATING,
    PROJECT_READY_FOR_REVIEW,
    PROJECT_PARTIALLY_APPROVED,
    PROJECT_APPROVED,
    PROJECT_PUBLISHING,
    PROJECT_PUBLISHED,
    PROJECT_COMPLETED,
    PROJECT_FAILED,
    PROJECT_ARCHIVED,
]

# --- Clip states ----------------------------------------------------------
CLIP_CANDIDATE = "candidate"
CLIP_RENDERING = "rendering"
CLIP_READY_FOR_REVIEW = "ready_for_review"
CLIP_EDITING = "editing"
CLIP_APPROVED = "approved"
CLIP_REJECTED = "rejected"
CLIP_QUEUED_FOR_PUBLISH = "queued_for_publish"
CLIP_SCHEDULED = "scheduled"
CLIP_PUBLISHING = "publishing"
CLIP_PUBLISHED = "published"
CLIP_PUBLISH_FAILED = "publish_failed"
CLIP_ARCHIVED = "archived"

CLIP_STATES = [
    CLIP_CANDIDATE,
    CLIP_RENDERING,
    CLIP_READY_FOR_REVIEW,
    CLIP_EDITING,
    CLIP_APPROVED,
    CLIP_REJECTED,
    CLIP_QUEUED_FOR_PUBLISH,
    CLIP_SCHEDULED,
    CLIP_PUBLISHING,
    CLIP_PUBLISHED,
    CLIP_PUBLISH_FAILED,
    CLIP_ARCHIVED,
]

# States where a clip may be approved or rejected.
CLIP_REVIEWABLE = {CLIP_READY_FOR_REVIEW, CLIP_EDITING, CLIP_REJECTED, CLIP_CANDIDATE}

# --- Job states -----------------------------------------------------------
JOB_PENDING = "pending"
JOB_QUEUED = "queued"
JOB_RUNNING = "running"
JOB_AWAITING_PROVIDER = "awaiting_provider"
JOB_SUCCEEDED = "succeeded"
JOB_FAILED = "failed"
JOB_RETRYING = "retrying"
JOB_CANCELLED = "cancelled"

JOB_TERMINAL = {JOB_SUCCEEDED, JOB_FAILED, JOB_CANCELLED}

JOB_TYPES = [
    "probe_asset",
    "extract_audio",
    "transcribe",
    "analyse",
    "render_clip",
    "publish_post",
    "sync_metrics",
    "import_url",
    "make_proxy",
]

# --- Asset states ---------------------------------------------------------
ASSET_PENDING = "pending"
ASSET_UPLOADED = "uploaded"
ASSET_PROCESSING = "processing"
ASSET_READY = "ready"
ASSET_FAILED = "failed"
ASSET_DELETED = "deleted"

# --- Social connection states --------------------------------------------
CONN_NOT_CONNECTED = "not_connected"
CONN_AUTHORIZING = "authorizing"
CONN_CONNECTED = "connected"
CONN_NEEDS_REAUTH = "needs_reauthorization"
CONN_PERMISSION_LIMITED = "permission_limited"
CONN_DISCONNECTED = "disconnected"
CONN_ERROR = "error"

# --- Social post states ---------------------------------------------------
POST_DRAFT = "draft"
POST_QUEUED = "queued"
POST_SCHEDULED = "scheduled"
POST_SUBMITTING = "submitting"
POST_PROCESSING = "processing"
POST_AWAITING_USER = "awaiting_platform_action"
POST_OUTCOME_UNKNOWN = "outcome_unknown"
POST_PUBLISHED = "published"
POST_FAILED = "failed"
POST_CANCELLED = "cancelled"

POST_STATES = [
    POST_DRAFT,
    POST_QUEUED,
    POST_SCHEDULED,
    POST_SUBMITTING,
    POST_PROCESSING,
    POST_AWAITING_USER,
    POST_OUTCOME_UNKNOWN,
    POST_PUBLISHED,
    POST_FAILED,
    POST_CANCELLED,
]

# --- Sync job types -------------------------------------------------------
SYNC_POST_METRICS = "post_metrics"
SYNC_ACCOUNT_SNAPSHOT = "account_snapshot"

# --- Approval actions -----------------------------------------------------
APPROVAL_APPROVED = "approved"
APPROVAL_REJECTED = "rejected"
APPROVAL_REVOKED = "revoked"

# --- Roles ----------------------------------------------------------------
ROLE_OWNER = "owner"
ROLE_ADMIN = "admin"
ROLE_EDITOR = "editor"
ROLE_REVIEWER = "reviewer"
ROLE_VIEWER = "viewer"

ROLE_RANK = {
    ROLE_VIEWER: 10,
    ROLE_REVIEWER: 20,
    ROLE_EDITOR: 30,
    ROLE_ADMIN: 40,
    ROLE_OWNER: 50,
}

# Default clip generation settings (pack section 4.3 / 5.3 D).
DEFAULT_TARGET_CLIPS = 8
MAX_TARGET_CLIPS = 50
MIN_TARGET_CLIPS = 5
DEFAULT_CLIP_MIN_SECONDS = 15
DEFAULT_CLIP_MAX_SECONDS = 60
DEFAULT_ASPECT_RATIO = "9:16"

OVERLAY_POSITIONS = {
    "top-left": ("24", "24"),
    "top-right": ("main_w-overlay_w-24", "24"),
    "bottom-left": ("24", "main_h-overlay_h-24"),
    "bottom-right": ("main_w-overlay_w-24", "main_h-overlay_h-24"),
    "center": ("(main_w-overlay_w)/2", "(main_h-overlay_h)/2"),
}

SUBMISSION_STATES = ["pending", "approved", "rejected"]

ASPECT_RATIOS = {
    "9:16": (1080, 1920),
    "1:1": (1080, 1080),
    "16:9": (1920, 1080),
    "4:5": (1080, 1350),
}

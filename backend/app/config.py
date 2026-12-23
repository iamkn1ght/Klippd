"""Application settings, loaded from environment variables."""

from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_SECRET = "dev-only-change-me-please-000000000000000000000000"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="KLIPPD_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    app_base_url: str = "http://127.0.0.1:8000"
    api_base_url: str = "http://127.0.0.1:8000"
    cors_origins: str = "http://127.0.0.1:3000"
    secret_key: str = DEV_SECRET

    database_url: str = "sqlite:///./data/klippd.db"
    # Small pools for free hosts. Neon can suspend idle computes; pre-ping and a
    # short retry on the first connect let the app wake the database cleanly.
    database_pool_size: int = 5
    database_max_overflow: int = 5
    database_pool_recycle_seconds: int = 300
    database_connect_retries: int = 3
    database_connect_retry_delay_seconds: float = 1.0
    worker_poll_seconds: float = 2.0
    worker_name: str = "worker-1"

    storage_provider: str = "local"
    data_dir: str = "./data"
    storage_bucket: str = ""
    storage_region: str = ""
    storage_endpoint: str = ""
    storage_access_key: str = ""
    storage_secret_key: str = ""
    # Largest download cache that S3Storage keeps under the work folder.
    storage_cache_mb: int = 1024
    # Free storage allowance for stored assets. Warn the admin at 80% and
    # block new uploads at 100%. Zero disables the quota check.
    storage_quota_mb: int = 1024
    max_upload_mb: int = 2048

    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"

    transcription_provider: str = "stub"
    transcription_api_key: str = ""
    # OpenAI is the default. For Groq use https://api.groq.com/openai/v1 with
    # KLIPPD_TRANSCRIPTION_MODEL=whisper-large-v3-turbo.
    transcription_base_url: str = "https://api.openai.com/v1"
    transcription_model: str = "whisper-1"
    llm_provider: str = "heuristic"

    tiktok_client_key: str = ""
    tiktok_client_secret: str = ""
    tiktok_redirect_uri: str = (
        "http://127.0.0.1:8000/api/v1/social-connections/tiktok/callback"
    )

    # Public browser keys for the Google Drive picker and YouTube link lookup.
    google_client_id: str = ""
    google_api_key: str = ""
    google_project_number: str = ""
    youtube_api_key: str = ""

    # Test-only fake social provider. Never enabled in production.
    fake_provider_enabled: bool = False
    fake_provider_mode: str = "success"

    youtube_client_id: str = ""
    youtube_client_secret: str = ""
    youtube_redirect_uri: str = (
        "http://127.0.0.1:8000/api/v1/social-connections/youtube/callback"
    )

    access_token_ttl_minutes: int = 60 * 24 * 14

    # Comma-separated proxy IPs or CIDRs whose X-Forwarded-For header is trusted.
    # Empty means the direct peer address is used for rate limits.
    trusted_proxies: str = ""

    # Rate limits (per client address, per window).
    rate_limit_enabled: bool = True
    rate_limit_requests: int = 300
    rate_limit_window_seconds: int = 60
    rate_limit_auth_requests: int = 20
    rate_limit_auth_window_seconds: int = 300
    rate_limit_upload_requests: int = 60
    rate_limit_upload_window_seconds: int = 3600
    rate_limit_publish_requests: int = 60
    rate_limit_publish_window_seconds: int = 3600
    rate_limit_contact_requests: int = 5
    rate_limit_contact_window_seconds: int = 3600
    rate_limit_review_requests: int = 5
    rate_limit_review_window_seconds: int = 3600

    # Monitoring thresholds.
    worker_stale_after_seconds: int = 120

    # Delete source video, proxy and audio after an editor downloads the export pack.
    auto_delete_source_after_export: bool = True

    # Retention policy. Zero disables a rule.
    retention_days: int = 0
    retention_audit_log_days: int = 365
    retention_job_days: int = 30
    # Contact requests default to 12 months. Zero turns the rule off.
    contact_retention_days: int = 365

    # Job retry policy and timeout.
    job_max_attempts: int = 3
    job_retry_base_seconds: int = 30
    # A running job older than this is marked failed, so no project stays on Importing.
    job_timeout_seconds: int = 1800

    # Product limits (open decisions in recap section 9.6).
    min_age: int = 18
    max_source_minutes: int = 90
    # Monthly source minutes per workspace. Zero means no cap yet.
    workspace_monthly_minutes_cap: int = 0

    # Structured log lines (JSON) for production log collectors.
    log_json: bool = False

    # Error tracking webhook. Empty means log only, no outbound call.
    error_webhook_url: str = ""
    # Discord webhook for new contact requests. Only reference, type and time go out.
    contact_discord_webhook_url: str = ""
    # Optional Cloudflare Turnstile on the public contact form. Off by default.
    contact_turnstile_enabled: bool = False
    contact_turnstile_site_key: str = ""
    contact_turnstile_secret_key: str = ""

    # Internal TikTok composer fields, behind a flag until the developer app is approved.
    feature_tiktok_composer: bool = False

    # Interactive API docs (/api/docs) and the OpenAPI schema (/api/openapi.json).
    # Empty means on in development and test, off in production.
    api_docs_enabled: bool | None = None

    @field_validator("secret_key")
    @classmethod
    def _secret_must_be_long(cls, value: str) -> str:
        if len(value) < 32:
            raise ValueError("KLIPPD_SECRET_KEY must be at least 32 characters long.")
        return value

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() in {"production", "prod"}

    @property
    def docs_enabled(self) -> bool:
        if self.api_docs_enabled is not None:
            return self.api_docs_enabled
        return not self.is_production

    @property
    def cors_origin_list(self) -> list[str]:
        """Allowed browser origins from comma-separated KLIPPD_CORS_ORIGINS."""
        origins: list[str] = []
        for item in self.cors_origins.split(","):
            origin = item.strip().rstrip("/")
            if origin and origin not in origins:
                origins.append(origin)
        app_origin = self.app_base_url.strip().rstrip("/")
        if app_origin and app_origin not in origins:
            origins.append(app_origin)
        return origins

    @property
    def data_path(self) -> Path:
        return Path(self.data_dir).resolve()

    @property
    def storage_path(self) -> Path:
        return self.data_path / "storage"

    @property
    def work_path(self) -> Path:
        return self.data_path / "work"

    @property
    def web_path(self) -> Path:
        return Path(__file__).resolve().parent.parent.parent / "web"

    def ensure_dirs(self) -> None:
        for path in (self.data_path, self.storage_path, self.work_path):
            path.mkdir(parents=True, exist_ok=True)

    def validate_runtime(self) -> None:
        """Refuse settings that would be unsafe in production."""
        if self.is_production:
            if self.secret_key == DEV_SECRET:
                raise RuntimeError("Refusing to start in production with the default secret key.")
            database_url = self.database_url.strip().lower()
            if not database_url.startswith(
                ("postgresql://", "postgresql+", "postgres://")
            ):
                raise RuntimeError(
                    "Production needs PostgreSQL. Set KLIPPD_DATABASE_URL to a postgresql:// URL from Neon."
                )
            provider = self.storage_provider.strip().lower()
            if provider == "local" or provider not in {"s3", "r2", "minio"}:
                raise RuntimeError(
                    "Production needs S3-compatible storage. Set KLIPPD_STORAGE_PROVIDER=s3 and the KLIPPD_STORAGE_* values."
                )
            missing = [
                name
                for name, value in {
                    "KLIPPD_STORAGE_BUCKET": self.storage_bucket,
                    "KLIPPD_STORAGE_ACCESS_KEY": self.storage_access_key,
                    "KLIPPD_STORAGE_SECRET_KEY": self.storage_secret_key,
                }.items()
                if not value.strip()
            ]
            if missing:
                raise RuntimeError(
                    "Production S3 storage is missing: " + ", ".join(missing) + "."
                )
            if not self.rate_limit_enabled:
                raise RuntimeError("Rate limiting cannot be disabled in production.")
            if self.fake_provider_enabled:
                raise RuntimeError("The fake provider cannot be enabled in production.")


@lru_cache
def get_settings() -> Settings:
    return Settings()


def generate_secret() -> str:
    """Helper for operators: print a strong secret key."""
    return secrets.token_urlsafe(48)

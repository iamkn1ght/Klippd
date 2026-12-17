"""A deterministic fake provider for safety tests.

It is registered only when ``KLIPPD_FAKE_PROVIDER_ENABLED`` is true, and the
production settings refuse to start with that flag on. Modes:

* ``success`` - the platform accepts the post;
* ``fail`` - the platform rejects it with a clear answer;
* ``timeout`` - the call times out before the platform accepts it;
* ``timeout_after_accept`` - the platform accepts it, then the answer is lost.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from .base import (
    AccountInfo,
    AccountSnapshot,
    Capabilities,
    MetricSnapshot,
    PostStatus,
    ProviderError,
    PublishResult,
    SocialProvider,
    TokenSet,
)

MODES = ("success", "fail", "timeout", "timeout_after_accept")


class FakeProvider(SocialProvider):
    key = "fake"
    display_name = "Fake platform (tests)"
    docs_url = ""

    def __init__(self, mode: str = "success") -> None:
        self.mode = mode if mode in MODES else "success"
        self.accepted: list[str] = []

    @property
    def is_configured(self) -> bool:
        return True

    @property
    def setup_message(self) -> str | None:
        return None

    def capabilities(self) -> Capabilities:
        return Capabilities(
            can_publish=True,
            publish_mode="direct",
            supports_scheduling=True,
            supports_post_metrics=True,
            supports_account_metrics=True,
            post_metrics=["views", "likes", "comments", "shares"],
            account_metrics=["follower_count"],
            character_limit=2200,
            requires_app_review=False,
            notes=["Test platform only."],
        )

    def authorization_url(self, *, state: str, code_challenge: str, redirect_uri: str) -> str:
        return f"https://example.test/fake?state={state}"

    def exchange_code(self, *, code: str, code_verifier: str, redirect_uri: str):
        return (
            TokenSet(
                access_token="fake-access",
                refresh_token="fake-refresh",
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                scopes=["video.publish"],
            ),
            AccountInfo(provider_account_id="fake-account", handle="@fake", account_type="creator"),
        )

    def refresh_tokens(self, refresh_token: str) -> TokenSet:
        return TokenSet(
            access_token="fake-access",
            refresh_token=refresh_token,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            scopes=["video.publish"],
        )

    def publish_video(self, *, access_token: str, media_path: Path, title: str, options: dict) -> PublishResult:
        assert media_path.is_file()
        if self.mode == "fail":
            return PublishResult(status="failed", detail="The platform rejected the video.")
        if self.mode == "timeout":
            raise ProviderError("timeout", "The platform did not answer in time.", retryable=True)
        post_id = f"fake-{len(self.accepted) + 1}"
        self.accepted.append(post_id)
        if self.mode == "timeout_after_accept":
            raise ProviderError(
                "timeout",
                "The platform accepted the video but the answer was lost.",
                retryable=True,
            )
        return PublishResult(
            status="published",
            platform_post_id=post_id,
            post_url=f"https://example.test/fake/{post_id}",
            request_id="fake-request",
        )

    def fetch_post_status(self, *, access_token: str, platform_post_id: str) -> PostStatus:
        return PostStatus(
            state="published",
            platform_post_id=platform_post_id,
            post_url=f"https://example.test/fake/{platform_post_id}",
        )

    def fetch_post_metrics(self, *, access_token: str, platform_post_id: str) -> MetricSnapshot:
        return MetricSnapshot(values={"views": 500, "likes": 10}, unavailable=["shares"])

    def fetch_account_metrics(self, *, access_token: str) -> AccountSnapshot:
        return AccountSnapshot(values={"follower_count": 100}, unavailable=[])

    def revoke(self, *, access_token: str) -> None:
        return None

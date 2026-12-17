"""Platform-independent social provider contract.

A method a platform does not support must raise ``ProviderError`` with
``code="unsupported"`` rather than return fake data. A provider without
credentials reports itself as not configured.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


class ProviderError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.details = details or {}


class ProviderNotConfigured(ProviderError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__("provider_not_configured", message, retryable=False, details=details)


@dataclass
class Capabilities:
    can_publish: bool = False
    publish_mode: str = "none"  # direct | upload_draft | none
    publish_modes: list[str] = field(default_factory=list)  # modes a user may pick
    supports_scheduling: bool = False
    supports_post_metrics: bool = False
    supports_account_metrics: bool = False
    post_metrics: list[str] = field(default_factory=list)
    account_metrics: list[str] = field(default_factory=list)
    character_limit: int | None = None
    requires_app_review: bool = True
    notes: list[str] = field(default_factory=list)

    def allowed_modes(self) -> list[str]:
        if self.publish_modes:
            return list(self.publish_modes)
        return [self.publish_mode] if self.publish_mode != "none" else []

    def to_dict(self) -> dict[str, Any]:
        return {
            "can_publish": self.can_publish,
            "publish_mode": self.publish_mode,
            "publish_modes": self.allowed_modes(),
            "supports_scheduling": self.supports_scheduling,
            "supports_post_metrics": self.supports_post_metrics,
            "supports_account_metrics": self.supports_account_metrics,
            "post_metrics": self.post_metrics,
            "account_metrics": self.account_metrics,
            "character_limit": self.character_limit,
            "requires_app_review": self.requires_app_review,
            "notes": self.notes,
        }


@dataclass
class TokenSet:
    access_token: str
    refresh_token: str | None = None
    expires_at: datetime | None = None
    scopes: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class AccountInfo:
    provider_account_id: str
    handle: str | None = None
    display_name: str | None = None
    account_type: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class PublishResult:
    # published | processing | awaiting_user | failed
    status: str
    platform_post_id: str | None = None
    post_url: str | None = None
    request_id: str | None = None
    detail: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class MetricSnapshot:
    values: dict[str, float | int | None] = field(default_factory=dict)
    unavailable: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)
    note: str | None = None


@dataclass
class AccountSnapshot:
    values: dict[str, int | None] = field(default_factory=dict)
    unavailable: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)
    note: str | None = None


@dataclass
class PostStatus:
    state: str  # processing | published | failed
    platform_post_id: str | None = None
    post_url: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    detail: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class SocialProvider(ABC):
    key: str = ""
    display_name: str = ""
    docs_url: str = ""

    @property
    @abstractmethod
    def is_configured(self) -> bool: ...

    @property
    @abstractmethod
    def setup_message(self) -> str | None: ...

    @abstractmethod
    def capabilities(self) -> Capabilities: ...

    @abstractmethod
    def authorization_url(self, *, state: str, code_challenge: str, redirect_uri: str) -> str: ...

    @abstractmethod
    def exchange_code(self, *, code: str, code_verifier: str, redirect_uri: str) -> tuple[TokenSet, AccountInfo]: ...

    @abstractmethod
    def refresh_tokens(self, refresh_token: str) -> TokenSet: ...

    @abstractmethod
    def publish_video(
        self,
        *,
        access_token: str,
        media_path: Path,
        title: str,
        options: dict[str, Any],
    ) -> PublishResult: ...

    @abstractmethod
    def fetch_post_status(self, *, access_token: str, platform_post_id: str) -> PostStatus: ...

    @abstractmethod
    def fetch_post_metrics(self, *, access_token: str, platform_post_id: str) -> MetricSnapshot: ...

    @abstractmethod
    def fetch_account_metrics(self, *, access_token: str) -> AccountSnapshot: ...

    @abstractmethod
    def revoke(self, *, access_token: str) -> None: ...

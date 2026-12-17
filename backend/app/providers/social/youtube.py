"""YouTube (Shorts) adapter.

Official documentation:
  https://developers.google.com/youtube/v3/guides/uploading_a_video
  https://developers.google.com/youtube/analytics/reference/reports

Checklist to confirm before production (last checked 2026-12-10):
  * App must pass Google OAuth verification for the ``youtube.upload`` scope.
  * Uploads are resumable; the first response gives a session URL.
  * ``privacyStatus=private`` uploads a draft the creator finishes in YouTube.
  * Post metrics come from the YouTube Analytics API for the owner's channel.

Without credentials every call raises ``ProviderNotConfigured``.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from ...config import get_settings
from .base import (
    AccountInfo,
    AccountSnapshot,
    Capabilities,
    MetricSnapshot,
    PostStatus,
    ProviderError,
    ProviderNotConfigured,
    PublishResult,
    SocialProvider,
    TokenSet,
)

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
ANALYTICS_URL = "https://youtubeanalytics.googleapis.com/v2/reports"

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]


class YouTubeProvider(SocialProvider):
    key = "youtube"
    display_name = "YouTube (Shorts)"
    docs_url = "https://developers.google.com/youtube/v3/guides/uploading_a_video"

    def __init__(self) -> None:
        settings = get_settings()
        self.client_id = settings.youtube_client_id
        self.client_secret = settings.youtube_client_secret
        self.redirect_uri = settings.youtube_redirect_uri

    @property
    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    @property
    def setup_message(self) -> str | None:
        if self.is_configured:
            return None
        return (
            "YouTube is not configured on this server. Create a Google Cloud project, "
            "enable the YouTube Data API v3 and YouTube Analytics API, add the OAuth "
            "redirect URI, then set KLIPPD_YOUTUBE_CLIENT_ID and "
            "KLIPPD_YOUTUBE_CLIENT_SECRET. Documentation: " + self.docs_url
        )

    def capabilities(self) -> Capabilities:
        return Capabilities(
            can_publish=self.is_configured,
            publish_mode="direct" if self.is_configured else "none",
            publish_modes=["direct", "upload_draft"] if self.is_configured else [],
            supports_scheduling=True,
            supports_post_metrics=self.is_configured,
            supports_account_metrics=self.is_configured,
            post_metrics=["views", "likes", "comments", "shares"],
            account_metrics=["follower_count", "post_count"],
            character_limit=100,
            requires_app_review=True,
            notes=[
                "A YouTube title is limited to 100 characters.",
                "Draft mode uploads the video as private; finish the post in YouTube Studio.",
                "Shorts need a vertical video of 60 seconds or less to appear in the Shorts feed.",
            ],
        )

    def _ensure_configured(self) -> None:
        if not self.is_configured:
            raise ProviderNotConfigured(
                self.setup_message or "YouTube is not configured.",
                {"docs": self.docs_url},
            )

    def _headers(self, access_token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {access_token}"}

    def _request(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = httpx.request(method, url, timeout=120, **kwargs)
        except httpx.HTTPError as exc:
            raise ProviderError("network_error", "YouTube could not be reached.", retryable=True) from exc
        if response.status_code == 401:
            raise ProviderError("authorization_expired", "YouTube authorization expired. Reconnect the account.")
        if response.status_code == 429 or response.status_code == 403 and "quota" in response.text.lower():
            raise ProviderError("rate_limited", "The YouTube quota is used up. Try again later.", retryable=True)
        if response.status_code >= 500:
            raise ProviderError("platform_unavailable", "YouTube is unavailable. Try again later.", retryable=True)
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if response.status_code >= 400:
            error = payload.get("error") or {}
            if isinstance(error, list) and error:
                error = error[0]
            message = error.get("message", "YouTube rejected the request.") if isinstance(error, dict) else "YouTube rejected the request."
            raise ProviderError(
                "platform_error",
                message,
                retryable=False,
                details={"status": response.status_code},
            )
        return payload

    # -- oauth -------------------------------------------------------------
    def authorization_url(self, *, state: str, code_challenge: str, redirect_uri: str) -> str:
        self._ensure_configured()
        params = {
            "client_id": self.client_id,
            "redirect_uri": redirect_uri or self.redirect_uri,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "access_type": "offline",
            "include_granted_scopes": "true",
            "prompt": "consent",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        return str(httpx.URL(AUTHORIZE_URL, params=params))

    def exchange_code(self, *, code: str, code_verifier: str, redirect_uri: str) -> tuple[TokenSet, AccountInfo]:
        self._ensure_configured()
        payload = self._request(
            "POST",
            TOKEN_URL,
            data={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri or self.redirect_uri,
                "code_verifier": code_verifier,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        tokens = self._token_set(payload)
        account = self._account(tokens.access_token)
        return tokens, account

    def _token_set(self, payload: dict[str, Any]) -> TokenSet:
        if not payload.get("access_token"):
            raise ProviderError("token_exchange_failed", "YouTube did not return an access token.")
        expires_in = payload.get("expires_in")
        scope = payload.get("scope") or ""
        return TokenSet(
            access_token=payload["access_token"],
            refresh_token=payload.get("refresh_token"),
            expires_at=(
                datetime.now(timezone.utc) + timedelta(seconds=int(expires_in)) if expires_in else None
            ),
            scopes=[item for item in str(scope).split() if item],
            raw={k: v for k, v in payload.items() if k not in {"access_token", "refresh_token"}},
        )

    def refresh_tokens(self, refresh_token: str) -> TokenSet:
        self._ensure_configured()
        payload = self._request(
            "POST",
            TOKEN_URL,
            data={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        return self._token_set(payload)

    def _account(self, access_token: str) -> AccountInfo:
        payload = self._request(
            "GET",
            CHANNELS_URL,
            params={"part": "snippet,statistics", "mine": "true"},
            headers=self._headers(access_token),
        )
        items = payload.get("items") or []
        if not items:
            raise ProviderError("account_lookup_failed", "YouTube did not return a channel for this account.")
        channel = items[0]
        snippet = channel.get("snippet") or {}
        stats = channel.get("statistics") or {}
        return AccountInfo(
            provider_account_id=channel.get("id", ""),
            handle=snippet.get("title"),
            display_name=snippet.get("title"),
            account_type="channel",
            raw={"subscriber_count": stats.get("subscriberCount"), "video_count": stats.get("videoCount")},
        )

    # -- publishing --------------------------------------------------------
    def publish_video(
        self,
        *,
        access_token: str,
        media_path: Path,
        title: str,
        options: dict[str, Any],
    ) -> PublishResult:
        self._ensure_configured()
        if not media_path.is_file():
            raise ProviderError("media_missing", "The clip file is missing on the server.")
        mode = options.get("publish_mode", "direct")
        privacy = "private" if mode == "upload_draft" else "public"
        metadata = {
            "snippet": {
                "title": title[:100],
                "description": title[:5000],
                "categoryId": "22",
            },
            "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
        }
        size = media_path.stat().st_size
        try:
            with open(media_path, "rb") as handle:
                response = httpx.post(
                    UPLOAD_URL,
                    params={"part": "snippet,status", "uploadType": "resumable"},
                    headers={
                        **self._headers(access_token),
                        "Content-Type": "application/json; charset=UTF-8",
                        "X-Upload-Content-Length": str(size),
                        "X-Upload-Content-Type": "video/mp4",
                    },
                    json=metadata,
                    timeout=120,
                )
                if response.status_code >= 300:
                    raise ProviderError(
                        "publish_init_failed",
                        "YouTube did not start the upload.",
                        details={"status": response.status_code},
                    )
                session_url = response.headers.get("location")
                if not session_url:
                    raise ProviderError("publish_init_failed", "YouTube returned no upload session.")
                handle.seek(0)
                upload = httpx.put(
                    session_url,
                    content=handle.read(),
                    headers={"Content-Type": "video/mp4", "Content-Length": str(size)},
                    timeout=900,
                )
        except httpx.HTTPError as exc:
            raise ProviderError("upload_failed", "The video upload to YouTube failed.", retryable=True) from exc
        if upload.status_code >= 300:
            raise ProviderError(
                "upload_failed",
                "YouTube rejected the video upload.",
                retryable=upload.status_code >= 500,
                details={"status": upload.status_code},
            )
        data = upload.json()
        video_id = data.get("id")
        if not video_id:
            raise ProviderError("publish_failed", "YouTube accepted the upload but returned no video id.")
        detail = (
            "Uploaded as a private draft. Finish the post in YouTube Studio."
            if mode == "upload_draft"
            else "Uploaded to YouTube."
        )
        return PublishResult(
            status="published",
            platform_post_id=video_id,
            post_url=f"https://youtube.com/shorts/{video_id}",
            request_id=video_id,
            detail=detail,
            raw={"id": video_id, "privacy": privacy},
        )

    def fetch_post_status(self, *, access_token: str, platform_post_id: str) -> PostStatus:
        self._ensure_configured()
        payload = self._request(
            "GET",
            VIDEOS_URL,
            params={"part": "status,snippet", "id": platform_post_id},
            headers=self._headers(access_token),
        )
        items = payload.get("items") or []
        if not items:
            return PostStatus(
                state="failed",
                platform_post_id=platform_post_id,
                error_code="post_missing",
                error_message="YouTube does not list this video. It may have been removed.",
            )
        status = items[0].get("status") or {}
        upload_status = status.get("uploadStatus")
        privacy = status.get("privacyStatus")
        if upload_status in {"rejected", "failed"}:
            return PostStatus(
                state="failed",
                platform_post_id=platform_post_id,
                error_code="platform_rejected",
                error_message=status.get("failureReason") or "YouTube rejected this video.",
            )
        return PostStatus(
            state="published",
            platform_post_id=platform_post_id,
            post_url=f"https://youtube.com/shorts/{platform_post_id}",
            detail=f"Privacy: {privacy}",
        )

    # -- metrics -----------------------------------------------------------
    def fetch_post_metrics(self, *, access_token: str, platform_post_id: str) -> MetricSnapshot:
        self._ensure_configured()
        payload = self._request(
            "GET",
            VIDEOS_URL,
            params={"part": "statistics", "id": platform_post_id},
            headers=self._headers(access_token),
        )
        items = payload.get("items") or []
        if not items:
            return MetricSnapshot(
                values={},
                unavailable=["views", "likes", "comments", "shares"],
                note="YouTube does not list this video yet.",
            )
        stats = items[0].get("statistics") or {}
        values = {
            "views": _int(stats.get("viewCount")),
            "likes": _int(stats.get("likeCount")),
            "comments": _int(stats.get("commentCount")),
        }
        # YouTube hides dislike counts and does not expose shares per video.
        unavailable = ["shares", "reach", "impressions", "saves", "clicks"]
        return MetricSnapshot(
            values={name: value for name, value in values.items() if value is not None},
            unavailable=unavailable,
            note="YouTube does not expose shares, reach or impressions for a single video.",
            raw=stats,
        )

    def fetch_account_metrics(self, *, access_token: str) -> AccountSnapshot:
        self._ensure_configured()
        payload = self._request(
            "GET",
            CHANNELS_URL,
            params={"part": "statistics", "mine": "true"},
            headers=self._headers(access_token),
        )
        items = payload.get("items") or []
        stats = (items[0].get("statistics") or {}) if items else {}
        values = {
            "follower_count": _int(stats.get("subscriberCount")),
            "post_count": _int(stats.get("videoCount")),
            "views": _int(stats.get("viewCount")),
        }
        unavailable = [name for name, value in values.items() if value is None]
        return AccountSnapshot(
            values=values,
            unavailable=unavailable,
            note="Counts are rounded by YouTube for large channels.",
            raw=stats,
        )

    def revoke(self, *, access_token: str) -> None:
        self._ensure_configured()
        try:
            httpx.post(REVOKE_URL, data={"token": access_token}, timeout=30)
        except httpx.HTTPError:
            return


def _int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


_ = json

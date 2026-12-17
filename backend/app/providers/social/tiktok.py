"""TikTok Content Posting API adapter.

Official documentation:
  https://developers.tiktok.com/doc/content-posting-api-get-started
  https://developers.tiktok.com/doc/oauth-user-access-token-management
  https://developers.tiktok.com/doc/tiktok-api-v2-video-list

Checklist to confirm before production (last checked 2026-12-10):
  * App must pass TikTok review and receive the ``video.publish`` scope.
  * Unaudited apps may only post with ``SELF_ONLY`` privacy.
  * Direct Post returns a ``publish_id``; final state needs status polling.
  * Post metrics come from ``/v2/video/list/`` on the creator's own videos.

Without credentials every call raises ``ProviderNotConfigured`` so the API
never reports a connection that does not exist.
"""

from __future__ import annotations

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

AUTHORIZE_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
USER_INFO_URL = "https://open.tiktokapis.com/v2/user/info/"
PUBLISH_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/video/init/"
PUBLISH_STATUS_URL = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"
VIDEO_LIST_URL = "https://open.tiktokapis.com/v2/video/list/"

SCOPES = ["user.info.basic", "user.info.stats", "video.publish", "video.list"]
CHUNK_SIZE = 10 * 1024 * 1024


class TikTokProvider(SocialProvider):
    key = "tiktok"
    display_name = "TikTok"
    docs_url = "https://developers.tiktok.com/doc/content-posting-api-get-started"

    def __init__(self) -> None:
        settings = get_settings()
        self.client_key = settings.tiktok_client_key
        self.client_secret = settings.tiktok_client_secret
        self.redirect_uri = settings.tiktok_redirect_uri

    # -- configuration -----------------------------------------------------
    @property
    def is_configured(self) -> bool:
        return bool(self.client_key and self.client_secret)

    @property
    def setup_message(self) -> str | None:
        if self.is_configured:
            return None
        return (
            "TikTok is not configured on this server. Create a TikTok developer app, "
            "request the video.publish scope, then set KLIPPD_TIKTOK_CLIENT_KEY and "
            "KLIPPD_TIKTOK_CLIENT_SECRET. Documentation: " + self.docs_url
        )

    def capabilities(self) -> Capabilities:
        return Capabilities(
            can_publish=self.is_configured,
            publish_mode="direct" if self.is_configured else "none",
            supports_scheduling=False,
            supports_post_metrics=self.is_configured,
            supports_account_metrics=self.is_configured,
            post_metrics=["views", "likes", "comments", "shares"],
            account_metrics=["follower_count", "following_count", "likes", "post_count"],
            character_limit=2200,
            requires_app_review=True,
            notes=[
                "TikTok may keep a post in review after upload. Klippd shows that state as processing.",
                "Unaudited apps can only publish with the SELF_ONLY privacy level.",
                "Scheduling is handled by Klippd, not by TikTok.",
            ],
        )

    def _ensure_configured(self) -> None:
        if not self.is_configured:
            raise ProviderNotConfigured(self.setup_message or "TikTok is not configured.", {"docs": self.docs_url})

    def _headers(self, access_token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json; charset=UTF-8"}

    def _request(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = httpx.request(method, url, timeout=120, **kwargs)
        except httpx.HTTPError as exc:
            raise ProviderError("network_error", "TikTok could not be reached.", retryable=True) from exc
        if response.status_code == 401:
            raise ProviderError("authorization_expired", "TikTok authorization expired. Reconnect the account.")
        if response.status_code == 429:
            raise ProviderError("rate_limited", "TikTok rate limit reached. Try again later.", retryable=True)
        if response.status_code >= 500:
            raise ProviderError("platform_unavailable", "TikTok is unavailable. Try again later.", retryable=True)
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if response.status_code >= 400:
            error = (payload.get("error") or {})
            raise ProviderError(
                error.get("code", "platform_error") if isinstance(error, dict) else "platform_error",
                error.get("message", "TikTok rejected the request.") if isinstance(error, dict) else "TikTok rejected the request.",
                retryable=False,
                details={"status": response.status_code},
            )
        return payload

    # -- oauth -------------------------------------------------------------
    def authorization_url(self, *, state: str, code_challenge: str, redirect_uri: str) -> str:
        self._ensure_configured()
        params = {
            "client_key": self.client_key,
            "scope": ",".join(SCOPES),
            "response_type": "code",
            "redirect_uri": redirect_uri or self.redirect_uri,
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
                "client_key": self.client_key,
                "client_secret": self.client_secret,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri or self.redirect_uri,
                "code_verifier": code_verifier,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        tokens = self._token_set(payload)
        account = self._account_from_userinfo(tokens.access_token)
        return tokens, account

    def _token_set(self, payload: dict[str, Any]) -> TokenSet:
        if not payload.get("access_token"):
            raise ProviderError("token_exchange_failed", "TikTok did not return an access token.")
        expires_in = payload.get("expires_in")
        scope = payload.get("scope") or ""
        return TokenSet(
            access_token=payload["access_token"],
            refresh_token=payload.get("refresh_token"),
            expires_at=(
                datetime.now(timezone.utc) + timedelta(seconds=int(expires_in)) if expires_in else None
            ),
            scopes=[item for item in str(scope).replace(",", " ").split() if item],
            raw={k: v for k, v in payload.items() if k not in {"access_token", "refresh_token"}},
        )

    def refresh_tokens(self, refresh_token: str) -> TokenSet:
        self._ensure_configured()
        payload = self._request(
            "POST",
            TOKEN_URL,
            data={
                "client_key": self.client_key,
                "client_secret": self.client_secret,
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        return self._token_set(payload)

    def _account_from_userinfo(self, access_token: str) -> AccountInfo:
        payload = self._request(
            "GET",
            USER_INFO_URL,
            params={"fields": "open_id,union_id,avatar_url,display_name"},
            headers=self._headers(access_token),
        )
        user = (payload.get("data") or {}).get("user") or {}
        open_id = user.get("open_id")
        if not open_id:
            raise ProviderError("account_lookup_failed", "TikTok did not return the account identity.")
        return AccountInfo(
            provider_account_id=open_id,
            handle=user.get("display_name"),
            display_name=user.get("display_name"),
            account_type="creator",
            raw={"avatar_url": user.get("avatar_url")},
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
        size = media_path.stat().st_size
        chunk_size = size if size <= CHUNK_SIZE else CHUNK_SIZE
        total_chunks = max(1, -(-size // chunk_size))
        body = {
            "post_info": {
                "title": title[:2200],
                "privacy_level": options.get("privacy_level", "SELF_ONLY"),
                "disable_comment": bool(options.get("disable_comment", False)),
                "disable_duet": bool(options.get("disable_duet", False)),
                "disable_stitch": bool(options.get("disable_stitch", False)),
                "video_cover_timestamp_ms": int(options.get("cover_timestamp_ms", 1000)),
            },
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": size,
                "chunk_size": chunk_size,
                "total_chunk_count": total_chunks,
            },
        }
        payload = self._request("POST", PUBLISH_INIT_URL, json=body, headers=self._headers(access_token))
        data = payload.get("data") or {}
        publish_id = data.get("publish_id")
        upload_url = data.get("upload_url")
        if not publish_id or not upload_url:
            error = payload.get("error") or {}
            raise ProviderError(
                "publish_init_failed",
                error.get("message", "TikTok did not accept the publish request."),
                retryable=False,
                details={"error_code": error.get("code")},
            )

        self._upload_chunks(upload_url, media_path, chunk_size)

        return PublishResult(
            status="processing",
            platform_post_id=publish_id,
            request_id=publish_id,
            detail="TikTok received the video. It will review and publish it.",
            raw=data,
        )

    def _upload_chunks(self, upload_url: str, media_path: Path, chunk_size: int) -> None:
        size = media_path.stat().st_size
        offset = 0
        with open(media_path, "rb") as handle:
            while offset < size:
                chunk = handle.read(chunk_size)
                end = offset + len(chunk) - 1
                try:
                    response = httpx.put(
                        upload_url,
                        content=chunk,
                        headers={
                            "Content-Type": "video/mp4",
                            "Content-Length": str(len(chunk)),
                            "Content-Range": f"bytes {offset}-{end}/{size}",
                        },
                        timeout=600,
                    )
                except httpx.HTTPError as exc:
                    raise ProviderError("upload_failed", "The video upload to TikTok failed.", retryable=True) from exc
                if response.status_code not in (200, 201, 206):
                    raise ProviderError(
                        "upload_failed",
                        "TikTok rejected a video chunk.",
                        retryable=response.status_code >= 500,
                        details={"status": response.status_code},
                    )
                offset += len(chunk)

    def fetch_post_status(self, *, access_token: str, platform_post_id: str) -> PostStatus:
        self._ensure_configured()
        payload = self._request(
            "POST",
            PUBLISH_STATUS_URL,
            json={"publish_id": platform_post_id},
            headers=self._headers(access_token),
        )
        data = payload.get("data") or {}
        state = str(data.get("status") or "PROCESSING").upper()
        post_ids = data.get("publicaly_available_post_id") or data.get("publicly_available_post_id") or []
        if state == "PUBLISH_COMPLETE":
            post_id = str(post_ids[0]) if post_ids else platform_post_id
            return PostStatus(
                state="published",
                platform_post_id=post_id,
                post_url=f"https://www.tiktok.com/video/{post_id}" if post_ids else None,
                detail="Published to TikTok.",
                raw=data,
            )
        if state == "FAILED":
            return PostStatus(
                state="failed",
                platform_post_id=platform_post_id,
                error_code=data.get("fail_reason") or "platform_publish_failed",
                error_message=data.get("fail_reason") or "TikTok could not publish this video.",
                raw=data,
            )
        return PostStatus(
            state="processing",
            platform_post_id=platform_post_id,
            detail=f"TikTok status: {state}",
            raw=data,
        )

    # -- metrics -----------------------------------------------------------
    def fetch_post_metrics(self, *, access_token: str, platform_post_id: str) -> MetricSnapshot:
        self._ensure_configured()
        payload = self._request(
            "POST",
            VIDEO_LIST_URL,
            params={
                "fields": "id,title,video_description,duration,like_count,comment_count,share_count,view_count"
            },
            json={},
            headers=self._headers(access_token),
        )
        videos = (payload.get("data") or {}).get("videos") or []
        video = next((item for item in videos if str(item.get("id")) == str(platform_post_id)), None)
        if video is None:
            return MetricSnapshot(
                values={},
                unavailable=["views", "likes", "comments", "shares"],
                note="TikTok did not return this video in the creator's video list yet.",
                raw={},
            )
        values = {
            "views": video.get("view_count"),
            "likes": video.get("like_count"),
            "comments": video.get("comment_count"),
            "shares": video.get("share_count"),
        }
        for name in ("reach", "impressions", "saves", "clicks", "average_watch_time_ms"):
            values.pop(name, None)
        unavailable = [
            name
            for name in ("reach", "impressions", "saves", "clicks", "average_watch_time_ms")
            if video.get(name) is None
        ]
        return MetricSnapshot(values=values, unavailable=unavailable, raw=video)

    def fetch_account_metrics(self, *, access_token: str) -> AccountSnapshot:
        self._ensure_configured()
        payload = self._request(
            "GET",
            USER_INFO_URL,
            params={"fields": "open_id,display_name,follower_count,following_count,likes_count,video_count"},
            headers=self._headers(access_token),
        )
        user = (payload.get("data") or {}).get("user") or {}
        values = {
            "follower_count": user.get("follower_count"),
            "following_count": user.get("following_count"),
            "likes": user.get("likes_count"),
            "post_count": user.get("video_count"),
        }
        unavailable = [name for name, value in values.items() if value is None]
        return AccountSnapshot(values=values, unavailable=unavailable, raw=user)

    def revoke(self, *, access_token: str) -> None:
        self._ensure_configured()
        try:
            self._request(
                "POST",
                "https://open.tiktokapis.com/v2/oauth/revoke/",
                data={"client_key": self.client_key, "client_secret": self.client_secret, "token": access_token},
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        except ProviderError:
            # Revocation best effort: local tokens are removed regardless.
            return

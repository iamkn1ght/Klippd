"""Small in-process rate limiter.

The limiter keeps a sliding window of request timestamps per key. It is enough
for one API process. With more than one process, put a shared limiter (Redis or
an API gateway) in front of the app.

Limits come from settings, per route group:

* ``auth``    - sign in and sign up (brute force protection),
* ``upload``  - upload content and asset download,
* ``publish`` - preview, confirmation and publication actions,
* ``default`` - every other API request.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
from ipaddress import ip_address, ip_network

from starlette.requests import Request
from starlette.responses import JSONResponse

from .config import get_settings

AUTH_PATHS = ("/api/v1/auth/signin", "/api/v1/auth/signup")
UPLOAD_PATHS = ("/api/v1/uploads/", "/api/v1/assets/")
PUBLISH_PATHS = (
    "/publish-preview",
    "/publish-confirmation",
    "/publish-confirmations",
    "/social-posts/",
)
CONTACT_PATHS = ("/api/v1/contact/requests", "/api/v1/contact/requests/lookup")
REVIEW_PATHS = ("/api/v1/reviews",)
EXEMPT_PATHS = ("/health", "/api/docs", "/api/openapi.json", "/", "/styles.css", "/app.js")


@dataclass(frozen=True)
class Limit:
    requests: int
    window_seconds: int


class SlidingWindowLimiter:
    """Thread-safe sliding window counter."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def check(self, key: str, limit: Limit, *, now: float | None = None) -> tuple[bool, int]:
        """Return ``(allowed, retry_after_seconds)`` for this key."""
        if limit.requests <= 0 or limit.window_seconds <= 0:
            return True, 0
        current = time.monotonic() if now is None else now
        cutoff = current - limit.window_seconds
        with self._lock:
            window = self._hits.setdefault(key, deque())
            while window and window[0] < cutoff:
                window.popleft()
            if len(window) >= limit.requests:
                retry_after = max(1, int(window[0] + limit.window_seconds - current) + 1)
                return False, retry_after
            window.append(current)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = SlidingWindowLimiter()


def limit_for(path: str) -> tuple[str, Limit]:
    settings = get_settings()
    if path in AUTH_PATHS:
        return "auth", Limit(settings.rate_limit_auth_requests, settings.rate_limit_auth_window_seconds)
    if any(path.startswith(prefix) for prefix in UPLOAD_PATHS):
        return "upload", Limit(settings.rate_limit_upload_requests, settings.rate_limit_upload_window_seconds)
    if any(part in path for part in PUBLISH_PATHS):
        return "publish", Limit(settings.rate_limit_publish_requests, settings.rate_limit_publish_window_seconds)
    if path in CONTACT_PATHS:
        return "contact", Limit(settings.rate_limit_contact_requests, settings.rate_limit_contact_window_seconds)
    if path in REVIEW_PATHS:
        return "review", Limit(settings.rate_limit_review_requests, settings.rate_limit_review_window_seconds)
    return "default", Limit(settings.rate_limit_requests, settings.rate_limit_window_seconds)


@lru_cache(maxsize=8)
def _trusted_networks(value: str):
    networks = []
    for item in value.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            if "/" in item:
                networks.append(ip_network(item, strict=False))
            elif ":" in item:
                networks.append(ip_network(item + "/128", strict=False))
            else:
                networks.append(ip_network(item + "/32", strict=False))
        except ValueError:
            continue
    return tuple(networks)


def _is_trusted(address: str, networks) -> bool:
    try:
        parsed = ip_address(address)
    except ValueError:
        return False
    return any(parsed in network for network in networks)


def client_key(request: Request) -> str:
    """Client address for rate limits.

    The X-Forwarded-For header is used only when the direct peer is in
    KLIPPD_TRUSTED_PROXIES (Caddy in production). Other peers cannot spoof
    their address. The chain is read from the right, so a client-supplied
    header cannot hide the real address that Caddy appended.
    """
    peer = request.client.host if request.client else "unknown"
    peer = peer or "unknown"
    networks = _trusted_networks(get_settings().trusted_proxies)
    if not networks or not _is_trusted(peer, networks):
        return peer
    forwarded = request.headers.get("x-forwarded-for", "")
    if not forwarded:
        return peer
    parts = [part.strip() for part in forwarded.split(",") if part.strip()]
    for candidate in reversed(parts):
        try:
            ip_address(candidate)
        except ValueError:
            continue
        if not _is_trusted(candidate, networks):
            return candidate
    return peer


async def rate_limit_middleware(request: Request, call_next):
    settings = get_settings()
    path = request.url.path
    if not settings.rate_limit_enabled or request.method == "OPTIONS":
        return await call_next(request)
    if path in EXEMPT_PATHS or not path.startswith("/api/"):
        return await call_next(request)

    group, limit = limit_for(path)
    allowed, retry_after = limiter.check(f"{group}:{client_key(request)}", limit)
    if not allowed:
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": str(retry_after)},
            content={
                "error": {
                    "code": "rate_limited",
                    "message": "Too many requests. Wait a moment and try again.",
                    "details": {"retry_after_seconds": retry_after, "group": group},
                }
            },
        )
    response = await call_next(request)
    response.headers["X-RateLimit-Limit"] = str(limit.requests)
    response.headers["X-RateLimit-Window"] = str(limit.window_seconds)
    return response

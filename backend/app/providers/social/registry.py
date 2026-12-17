"""Provider registry.

Platforms are registered here. A provider whose credentials are missing still
appears in the list, with an honest setup message.
"""

from __future__ import annotations

from typing import Callable

from ...config import get_settings
from .base import ProviderError, SocialProvider
from .fake import FakeProvider
from .tiktok import TikTokProvider
from .youtube import YouTubeProvider

_BUILDERS: dict[str, Callable[[], SocialProvider]] = {
    "tiktok": TikTokProvider,
    "youtube": YouTubeProvider,
}

if get_settings().fake_provider_enabled:  # test and local safety checks only
    _BUILDERS["fake"] = lambda: FakeProvider(get_settings().fake_provider_mode)
_OVERRIDES: dict[str, SocialProvider] = {}


def register_provider(key: str, builder: Callable[[], SocialProvider]) -> None:
    _BUILDERS[key] = builder


def set_provider_override(provider: SocialProvider) -> None:
    """Test hook: replace a provider with a deterministic fake."""
    _OVERRIDES[provider.key] = provider


def clear_provider_overrides() -> None:
    _OVERRIDES.clear()


def get_provider(key: str) -> SocialProvider:
    if key in _OVERRIDES:
        return _OVERRIDES[key]
    builder = _BUILDERS.get(key)
    if builder is None:
        raise ProviderError("unknown_platform", f"Platform '{key}' is not supported.", retryable=False)
    return builder()


def provider_statuses() -> list[dict]:
    """List every known platform with configuration state.

    ``KLIPPD_SOCIAL_PLATFORMS`` is not needed: platforms stay listed even when
    disabled, so the UI can explain what is required.
    """
    settings = get_settings()
    result = []
    for key, builder in _BUILDERS.items():
        provider = _OVERRIDES.get(key) or builder()
        result.append(
            {
                "key": key,
                "display_name": provider.display_name,
                "configured": provider.is_configured,
                "setup_message": provider.setup_message,
                "capabilities": provider.capabilities().to_dict(),
            }
        )
    _ = settings  # settings are read by the providers themselves
    return result

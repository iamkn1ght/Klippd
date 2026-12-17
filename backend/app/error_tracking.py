"""Small error tracker: structured log line plus an optional webhook.

Set KLIPPD_ERROR_WEBHOOK_URL to send each server error as JSON to your
collector. Slack and Discord incoming webhooks are recognized and get the
field they expect (``text`` for Slack, ``content`` for Discord). Any other URL
gets the raw JSON payload. A failed webhook never breaks a request or a job.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from .config import get_settings
from .logging_setup import request_id_var

logger = logging.getLogger("klippd.errors")


def _is_slack(url: str) -> bool:
    host = (httpx.URL(url).host or "").lower()
    return host == "hooks.slack.com" or host.endswith(".slack.com")


def _is_discord(url: str) -> bool:
    host = (httpx.URL(url).host or "").lower()
    return host in {"discord.com", "discordapp.com"} or host.endswith(".discord.com") or host.endswith(
        ".discordapp.com"
    )


def _summary_text(payload: dict[str, Any]) -> str:
    text = (
        f"Klippd error: {payload.get('error', 'Error')} in {payload.get('where', 'unknown')}: "
        f"{payload.get('message', '')}"
    )
    request_id = payload.get("request_id")
    if request_id:
        text += f" (request {request_id})"
    context = payload.get("context") or {}
    if context:
        text += " context=" + json.dumps(context, default=str, sort_keys=True)
    return text[:1900]


def build_webhook_body(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Return the JSON body the target webhook expects."""
    if _is_slack(url):
        return {"text": _summary_text(payload)}
    if _is_discord(url):
        return {"content": _summary_text(payload)}
    return payload


def capture_exception(
    exc: BaseException,
    *,
    where: str,
    context: dict[str, Any] | None = None,
) -> None:
    payload = {
        "where": where,
        "error": type(exc).__name__,
        "message": str(exc)[:1000],
        "request_id": request_id_var.get(),
        "context": context or {},
    }
    logger.error("error_tracking %s", json.dumps(payload, default=str))
    url = get_settings().error_webhook_url
    if not url:
        return
    try:
        response = httpx.post(url, json=build_webhook_body(url, payload), timeout=3.0)
        status = getattr(response, "status_code", None)
        if status is not None and status >= 400:
            logger.warning("Error tracking webhook returned HTTP %s.", status)
    except Exception:
        logger.warning("Error tracking webhook could not be reached.")

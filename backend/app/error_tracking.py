"""Small error tracker: structured log line plus an optional webhook.

Set KLIPPD_ERROR_WEBHOOK_URL to send each server error as JSON to your
collector. A failed webhook never breaks a request or a job.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from .config import get_settings
from .logging_setup import request_id_var

logger = logging.getLogger("klippd.errors")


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
        httpx.post(url, json=payload, timeout=3.0)
    except Exception:
        logger.warning("Error tracking webhook could not be reached.")

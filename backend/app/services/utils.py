"""Small shared serialisers."""

from __future__ import annotations

import json

from ..db import iso
from ..models import EditVersion


def version_summary(version: EditVersion) -> dict:
    try:
        config = json.loads(version.edit_config_json or "{}")
    except json.JSONDecodeError:
        config = {}
    return {
        "id": version.id,
        "version_number": version.version_number,
        "rendered_asset_id": version.rendered_asset_id,
        "created_by": version.created_by,
        "created_at": iso(version.created_at),
        "config": config,
    }

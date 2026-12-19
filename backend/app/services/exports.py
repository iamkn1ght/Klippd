"""Export pack: one zip per batch with clips, captions and rule results."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Asset, Campaign, Clip, Project
from ..storage import StorageError, get_storage
from .campaigns import check_requirements


def _safe_name(value: str, fallback: str) -> str:
    cleaned = "".join(character for character in value if character.isalnum() or character in " -_")
    cleaned = cleaned.strip().replace(" ", "-")[:80]
    return cleaned or fallback


def build_pack(db: Session, project: Project) -> tuple[bytes, dict]:
    clips = list(
        db.scalars(select(Clip).where(Clip.project_id == project.id).order_by(Clip.created_at))
    )
    campaign = db.get(Campaign, project.campaign_id) if project.campaign_id else None
    tags = []
    if campaign is not None:
        tags = json.loads(campaign.required_hashtags_json or "[]")

    buffer = io.BytesIO()
    included = 0
    missing: list[str] = []
    requirement_lines: list[str] = []
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        from . import contact as contact_service

        for index, clip in enumerate(clips, start=1):
            asset = db.get(Asset, clip.rendered_asset_id) if clip.rendered_asset_id else None
            name = f"{index:02d}-{_safe_name(clip.title, clip.id[:8])}"
            if contact_service.clip_suspension_reason(db, clip):
                missing.append(f"{name}: suspended")
                continue
            if asset is None:
                missing.append(f"{name}: no rendered file")
                continue
            try:
                data = get_storage().read_bytes(asset.storage_key)
            except (StorageError, FileNotFoundError):
                missing.append(f"{name}: file is missing from storage")
                continue
            archive.writestr(f"clips/{name}.mp4", data)
            caption = clip.title.strip()
            hashtags = " ".join(f"#{tag}" for tag in tags)
            archive.writestr(
                f"clips/{name}.txt",
                f"{caption}\n\n{hashtags}\n\nClip: {clip.start_ms / 1000:.1f}s to {clip.end_ms / 1000:.1f}s\n"
                f"Aspect: {clip.aspect_ratio}\nStatus: {clip.status}\n",
            )
            included += 1
            result = check_requirements(db, clip, campaign)
            for check in result.checks:
                mark = "PASS" if check.passed else "FAIL" if check.passed is False else "CHECK"
                requirement_lines.append(f"{name} | {mark} | {check.rule} | {check.detail}")

        if campaign is not None:
            archive.writestr(
                "campaign.txt",
                f"Campaign: {campaign.name}\n"
                f"Length: {campaign.min_len_s}-{campaign.max_len_s}s\n"
                f"Rate per 1k views: {campaign.rate_per_1k if campaign.rate_per_1k is not None else 'not set'}\n"
                f"Minimum payout: {campaign.min_payout if campaign.min_payout is not None else 'not set'}\n"
                f"Cap per clip: {campaign.cap_per_clip if campaign.cap_per_clip is not None else 'not set'}\n"
                f"Required hashtags: {' '.join('#' + tag for tag in tags) or 'none'}\n"
                f"Required text: {campaign.required_caption_text or 'none'}\n"
                f"Notes: {campaign.notes or 'none'}\n",
            )
        archive.writestr(
            "requirements.txt",
            "\n".join(requirement_lines) or "No campaign rules were checked.",
        )
        if missing:
            archive.writestr("MISSING.txt", "\n".join(missing))
        archive.writestr(
            "README.txt",
            f"Klippd export pack for {project.title}\n"
            f"Clips included: {included} of {len(clips)}\n\n"
            "Each .mp4 has a matching .txt with the caption and hashtags.\n"
            "Check requirements.txt for the campaign rule result per clip.\n"
            "A clip that is not approved must not be posted.\n",
        )
    return buffer.getvalue(), {"clips": included, "total": len(clips), "missing": missing}

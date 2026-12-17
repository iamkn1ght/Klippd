"""Campaign presets, the brief reader and the clip requirement checker."""

from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..constants import OVERLAY_POSITIONS
from ..errors import not_found, unprocessable
from ..models import Campaign, Clip, Project, Submission
from ..schemas import CampaignOut, RequirementCheck, RequirementsOut, campaign_effective_status


def list_campaigns(db: Session, workspace_id: str) -> list[Campaign]:
    return list(
        db.scalars(select(Campaign).where(Campaign.workspace_id == workspace_id).order_by(Campaign.name))
    )


def get_campaign(db: Session, workspace_id: str, campaign_id: str) -> Campaign:
    campaign = db.get(Campaign, campaign_id)
    if campaign is None or campaign.workspace_id != workspace_id:
        raise not_found("Campaign")
    return campaign


def _clean_hashtags(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        tag = str(value).strip().lstrip("#")
        if not tag or tag.lower() in seen:
            continue
        seen.add(tag.lower())
        result.append(tag[:80])
    return result[:30]


def _clean_list(values: list[str], limit: int = 30) -> list[str]:
    result: list[str] = []
    for value in values or []:
        item = str(value).strip()[:200]
        if item and item not in result:
            result.append(item)
    return result[:limit]


def create_campaign(db: Session, workspace_id: str, data: dict[str, Any]) -> Campaign:
    campaign = Campaign(
        workspace_id=workspace_id,
        name=str(data["name"]).strip(),
        platforms_json=json.dumps([str(item)[:40] for item in data.get("platforms", [])]),
        rate_per_1k=data.get("rate_per_1k"),
        min_payout=data.get("min_payout"),
        cap_per_clip=data.get("cap_per_clip"),
        min_len_s=int(data.get("min_len_s") or 15),
        max_len_s=int(data.get("max_len_s") or 60),
        required_hashtags_json=json.dumps(_clean_hashtags(data.get("required_hashtags", []))),
        required_caption_text=(data.get("required_caption_text") or None),
        overlay_asset_id=data.get("overlay_asset_id"),
        overlay_position=data.get("overlay_position") or "bottom-right",
        fan_page_required=bool(data.get("fan_page_required")),
        notes=data.get("notes"),
        marketplace=(data.get("marketplace") or None),
        status=data.get("status") or "active",
        ends_at=data.get("ends_at"),
        budget_paid_pct=data.get("budget_paid_pct"),
        allowed_formats_json=json.dumps([str(item)[:40] for item in data.get("allowed_formats", [])]),
        disclosure_hashtags_json=json.dumps(_clean_hashtags(data.get("disclosure_hashtags", []))),
        overlay_allowed=bool(data.get("overlay_allowed", False)),
        music_allowed=bool(data.get("music_allowed", True)),
        story_allowed=bool(data.get("story_allowed", True)),
        collab_allowed=bool(data.get("collab_allowed", True)),
        unique_per_account=bool(data.get("unique_per_account", False)),
        ai_no_training_required=bool(data.get("ai_no_training_required", False)),
        language=(data.get("language") or None),
        source_link=(data.get("source_link") or None),
        theme_notes=(data.get("theme_notes") or None),
        manual_checklist_json=json.dumps(_clean_list(data.get("manual_checklist", []))),
    )
    if campaign.overlay_position not in OVERLAY_POSITIONS:
        raise unprocessable("bad_overlay_position", "Choose a known overlay position.")
    db.add(campaign)
    db.commit()
    return campaign


def update_campaign(db: Session, campaign: Campaign, data: dict[str, Any]) -> Campaign:
    if "name" in data and data["name"]:
        campaign.name = str(data["name"]).strip()
    if "platforms" in data and data["platforms"] is not None:
        campaign.platforms_json = json.dumps([str(item)[:40] for item in data["platforms"]])
    for field in ("rate_per_1k", "min_payout", "cap_per_clip", "budget_paid_pct"):
        if field in data:
            setattr(campaign, field, data[field])
    if "min_len_s" in data and data["min_len_s"] is not None:
        campaign.min_len_s = int(data["min_len_s"])
    if "max_len_s" in data and data["max_len_s"] is not None:
        campaign.max_len_s = int(data["max_len_s"])
    if campaign.max_len_s <= campaign.min_len_s:
        raise unprocessable("bad_campaign_length", "max_len_s must be greater than min_len_s.")
    if "required_hashtags" in data and data["required_hashtags"] is not None:
        campaign.required_hashtags_json = json.dumps(_clean_hashtags(data["required_hashtags"]))
    for field in ("required_caption_text", "overlay_asset_id", "notes", "marketplace", "language", "source_link", "theme_notes"):
        if field in data:
            setattr(campaign, field, data[field] or None)
    if "overlay_position" in data and data["overlay_position"]:
        if data["overlay_position"] not in OVERLAY_POSITIONS:
            raise unprocessable("bad_overlay_position", "Choose a known overlay position.")
        campaign.overlay_position = data["overlay_position"]
    if "status" in data and data["status"]:
        campaign.status = data["status"]
    if "ends_at" in data:
        campaign.ends_at = data["ends_at"]
    if "allowed_formats" in data and data["allowed_formats"] is not None:
        campaign.allowed_formats_json = json.dumps([str(item)[:40] for item in data["allowed_formats"]])
    if "disclosure_hashtags" in data and data["disclosure_hashtags"] is not None:
        campaign.disclosure_hashtags_json = json.dumps(_clean_hashtags(data["disclosure_hashtags"]))
    for field in (
        "fan_page_required",
        "overlay_allowed",
        "music_allowed",
        "story_allowed",
        "collab_allowed",
        "unique_per_account",
        "ai_no_training_required",
    ):
        if field in data and data[field] is not None:
            setattr(campaign, field, bool(data[field]))
    if "manual_checklist" in data and data["manual_checklist"] is not None:
        campaign.manual_checklist_json = json.dumps(_clean_list(data["manual_checklist"]))
    db.commit()
    return campaign


def delete_campaign(db: Session, campaign: Campaign) -> None:
    # Projects keep working; their campaign link becomes empty.
    for project in db.scalars(select(Project).where(Project.campaign_id == campaign.id)):
        project.campaign_id = None
    db.delete(campaign)
    db.commit()


def _render_config(db: Session, clip: Clip) -> dict[str, Any]:
    if not clip.current_version_id:
        return {}
    from ..models import EditVersion

    version = db.get(EditVersion, clip.current_version_id)
    if version is None:
        return {}
    try:
        return json.loads(version.edit_config_json or "{}")
    except json.JSONDecodeError:
        return {}


def _format_allowed(allowed: list[str], aspect: str) -> bool:
    names = {str(item).strip().lower() for item in allowed}
    if aspect.lower() in names:
        return True
    if aspect == "9:16" and names & {"vertical", "reels", "shorts", "tiktok"}:
        return True
    if aspect == "16:9" and names & {"horizontal", "landscape", "youtube"}:
        return True
    return False


def _caption_tags(caption: str) -> list[str]:
    return _clean_hashtags(
        [part.strip() for part in caption.replace("\n", " ").split() if part.strip().startswith("#")]
    )


def check_requirements(
    db: Session,
    clip: Clip,
    campaign: Campaign | None,
    *,
    caption: str | None = None,
    platform: str | None = None,
) -> RequirementsOut:
    """Check one clip against a campaign. A missing input gives ``None``.

    ``None`` means "cannot tell yet", for example a caption that has not been
    written. It is never shown as a pass or a failure.

    Every check has a kind:
    * ``auto`` - Klippd checked it;
    * ``confirm`` - a person must confirm it;
    * ``cannot`` - no tool can check it by hand.
    A green list never means the campaign will approve the clip.
    """
    if campaign is None:
        return RequirementsOut(
            campaign=None,
            checks=[],
            failed=0,
            warnings=["This clip has no campaign preset, so no rules were checked."],
        )

    checks: list[RequirementCheck] = []
    seconds = clip.duration_ms / 1000
    length_ok = campaign.min_len_s <= seconds <= campaign.max_len_s
    checks.append(
        RequirementCheck(
            rule="Length",
            passed=length_ok,
            detail=f"{seconds:.1f}s of {campaign.min_len_s}–{campaign.max_len_s}s",
        )
    )

    aspect_ok = clip.aspect_ratio == "9:16"
    checks.append(
        RequirementCheck(
            rule="Vertical 9:16",
            passed=aspect_ok,
            detail=f"Clip is {clip.aspect_ratio}",
        )
    )

    allowed_formats = json.loads(campaign.allowed_formats_json or "[]")
    if allowed_formats:
        checks.append(
            RequirementCheck(
                rule="Allowed format",
                passed=_format_allowed(allowed_formats, clip.aspect_ratio),
                detail=f"Clip is {clip.aspect_ratio}. Campaign allows: {', '.join(allowed_formats)}",
            )
        )

    disclosure_tags = json.loads(campaign.disclosure_hashtags_json or "[]")
    if caption is None:
        checks.append(
            RequirementCheck(rule="Required text", passed=None, detail="Write a caption to check this rule.")
        )
        checks.append(
            RequirementCheck(rule="Required hashtags", passed=None, detail="Write a caption to check this rule.")
        )
        if disclosure_tags:
            checks.append(
                RequirementCheck(
                    rule="Disclosure hashtags", passed=None, detail="Write a caption to check this rule."
                )
            )
    else:
        if campaign.required_caption_text:
            text_ok = campaign.required_caption_text.lower() in caption.lower()
            checks.append(
                RequirementCheck(
                    rule="Required text",
                    passed=text_ok,
                    detail=f"Must contain: {campaign.required_caption_text}",
                )
            )
        tags = _caption_tags(caption)
        missing = [
            tag
            for tag in json.loads(campaign.required_hashtags_json or "[]")
            if tag.lower() not in {item.lower() for item in tags}
        ]
        checks.append(
            RequirementCheck(
                rule="Required hashtags",
                passed=not missing,
                detail="Missing: " + ", ".join(f"#{tag}" for tag in missing) if missing else "All hashtags present",
            )
        )
        if disclosure_tags:
            missing_disclosure = [
                tag for tag in disclosure_tags if tag.lower() not in {item.lower() for item in tags}
            ]
            checks.append(
                RequirementCheck(
                    rule="Disclosure hashtags",
                    passed=not missing_disclosure,
                    detail=(
                        "Missing: " + ", ".join(f"#{tag}" for tag in missing_disclosure)
                        if missing_disclosure
                        else "Disclosure present"
                    ),
                )
            )

    if platform and json.loads(campaign.platforms_json or "[]"):
        allowed = [str(item).lower() for item in json.loads(campaign.platforms_json)]
        checks.append(
            RequirementCheck(
                rule="Platform",
                passed=platform.lower() in allowed,
                detail=f"{platform} of {', '.join(allowed)}",
            )
        )

    config = _render_config(db, clip)
    if campaign.overlay_asset_id:
        applied = config.get("overlay_asset_id") == campaign.overlay_asset_id
        checks.append(
            RequirementCheck(
                rule="Overlay",
                passed=applied,
                detail="Overlay is burned in" if applied else "Render the clip again to apply the overlay",
            )
        )
    if not campaign.overlay_allowed and config.get("overlay_asset_id"):
        checks.append(
            RequirementCheck(
                rule="Overlay allowed",
                passed=False,
                detail="This campaign does not allow an overlay. Use a clip without one.",
            )
        )

    if campaign.fan_page_required:
        checks.append(
            RequirementCheck(
                rule="Fan page account",
                passed=None,
                detail="Check the account by hand: this campaign asks for a fan page.",
                kind="cannot",
            )
        )
    if campaign.unique_per_account:
        checks.append(
            RequirementCheck(
                rule="One post per account",
                passed=None,
                detail="Post this clip on one account only. Klippd cannot see your other accounts.",
                kind="confirm",
            )
        )
    if campaign.language:
        checks.append(
            RequirementCheck(
                rule="Language",
                passed=None,
                detail=f"Campaign asks for {campaign.language}. Check the spoken language by hand.",
                kind="cannot",
            )
        )
    for item in json.loads(campaign.manual_checklist_json or "[]"):
        checks.append(
            RequirementCheck(rule="Manual check", passed=None, detail=str(item), kind="cannot")
        )

    failed = sum(1 for check in checks if check.passed is False)
    warnings: list[str] = []
    if failed:
        warnings.append(f"{failed} campaign rule(s) fail. Fix them before export.")
    if not clip.approved_at:
        warnings.append("The clip is not approved.")

    campaign_status = campaign_effective_status(campaign)
    if campaign_status == "locked":
        warnings.append("This campaign is locked. Work started now may not be accepted.")
    elif campaign_status == "in_review":
        warnings.append("This campaign has ended. Views before the end date still count. New clips may not.")
    elif campaign_status == "completed":
        warnings.append("This campaign is completed.")
    if campaign.ai_no_training_required:
        warnings.append("This campaign asks that content is not used for AI training. Klippd does not train on your content.")
    warnings.append("Klippd checks the rules it can see. A green list never means the campaign will approve the clip.")

    duplicate_warnings: list[str] = []
    posts = list(db.scalars(select(Submission).where(Submission.clip_id == clip.id)))
    if posts:
        platforms = [row.platform.lower() for row in posts]
        repeated = sorted({item for item in platforms if platforms.count(item) > 1})
        if repeated:
            duplicate_warnings.append("This clip has more than one post on: " + ", ".join(repeated) + ".")
        if len(set(platforms)) > 1:
            duplicate_warnings.append(
                "This clip is posted on more than one platform or account. Check the campaign rule on duplicate posts."
            )

    ranking_hints: list[str] = []
    if campaign.theme_notes:
        for line in campaign.theme_notes.replace("\r", "").split("\n"):
            text = line.strip(" -•\t")
            if text:
                ranking_hints.append(text[:240])
            if len(ranking_hints) >= 5:
                break

    return RequirementsOut(
        campaign=CampaignOut.from_row(campaign),
        checks=checks,
        failed=failed,
        warnings=warnings,
        ranking_hints=ranking_hints,
        campaign_status=campaign_status,
        duplicate_warnings=duplicate_warnings,
    )


# ------------------------------------------------------------ brief reader
PLATFORM_WORDS = {
    "tiktok": "tiktok",
    "instagram": "instagram",
    "insta": "instagram",
    "reels": "instagram",
    "youtube": "youtube",
    "shorts": "youtube",
    "facebook": "facebook",
    "twitter": "x",
    "snapchat": "snapchat",
}
LANGUAGES = ["english", "swahili", "french", "spanish", "portuguese", "german", "arabic", "hindi"]
HASHTAG = re.compile(r"#([A-Za-z0-9_]{2,40})")
RANGE_LENGTH = re.compile(r"(\d{1,3})\s*(?:-|–|—|to)\s*(\d{1,3})\s*(?:s\b|sec|seconds?)", re.I)
MAX_LENGTH = re.compile(r"(?:under|max(?:imum)?|no more than|less than)\s*(\d{1,3})\s*(?:s\b|sec|seconds?)", re.I)
MIN_LENGTH = re.compile(r"(?:at least|min(?:imum)?|over)\s*(\d{1,3})\s*(?:s\b|sec|seconds?)", re.I)
RATE = re.compile(r"(?:kes|ksh|usd|\$|£|€)\s?([0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:/|per)\s*(?:1[,.]?000|1k)\s*views?", re.I)
MIN_PAYOUT = re.compile(
    r"minimum\s+(?:payout|payment|balance|withdrawal)[^.\n]{0,40}?(?:kes|ksh|usd|\$|£|€)?\s?([0-9][0-9,]*(?:\.[0-9]+)?)",
    re.I,
)
CAP = re.compile(
    r"(?:cap(?:ped)?(?:\s+at)?|up to)\s*(?:kes|ksh|usd|\$|£|€)?\s?([0-9][0-9,]*(?:\.[0-9]+)?)\s*per\s+clip",
    re.I,
)
QUOTED = re.compile(r"[\"“”']([^\"“”']{2,120})[\"“”']")
ENDS = re.compile(r"(?:ends?|deadline|until|closes?)\D{0,20}(\d{4}-\d{2}-\d{2})", re.I)
FORMATS = re.compile(r"\b(9:16|16:9|1:1|4:5|vertical|horizontal)\b", re.I)
OBLIGATION = re.compile(r"\b(must|should|required?|need|do not|never|only)\b", re.I)


def _number(text: str) -> float:
    return float(text.replace(",", ""))


def parse_brief(text: str) -> dict:
    """Read rules from pasted brief text. Every rule needs the user to confirm it.

    This is a helper, not an authority. It never saves a campaign by itself.
    """
    raw = (text or "").strip()
    lower = raw.lower()
    rules: list[dict[str, Any]] = []
    used: set[str] = set()
    sources: list[str] = []

    def add(rule: str, value: Any, source: str) -> None:
        if rule in used:
            return
        used.add(rule)
        sources.append(source.lower())
        rules.append(
            {"rule": rule, "value": value, "needs_confirmation": True, "source": source.strip()[:240]}
        )

    match = RANGE_LENGTH.search(raw)
    if match:
        low, high = int(match.group(1)), int(match.group(2))
        if high > low:
            add("length_seconds", {"min_len_s": low, "max_len_s": high}, match.group(0))
    if "length_seconds" not in used:
        match = MAX_LENGTH.search(raw)
        if match:
            add("length_seconds", {"max_len_s": int(match.group(1))}, match.group(0))
        match = MIN_LENGTH.search(raw)
        if match:
            add("length_seconds", {"min_len_s": int(match.group(1))}, match.group(0))

    platforms = sorted({value for word, value in PLATFORM_WORDS.items() if re.search(rf"\b{word}\b", lower)})
    if platforms:
        add("platforms", platforms, ", ".join(platforms))

    match = RATE.search(raw)
    if match:
        add("rate_per_1k", _number(match.group(1)), match.group(0))
    match = MIN_PAYOUT.search(raw)
    if match:
        add("min_payout", _number(match.group(1)), match.group(0))
    match = CAP.search(raw)
    if match:
        add("cap_per_clip", _number(match.group(1)), match.group(0))

    tags = _clean_hashtags(HASHTAG.findall(raw))
    if tags:
        add("required_hashtags", tags, " ".join(f"#{tag}" for tag in tags))
        if any(word in lower for word in ("disclosure", "paid partnership", "sponsored", "ad ")):
            for line in raw.splitlines():
                line_lower = line.lower()
                if any(word in line_lower for word in ("disclosure", "paid partnership", "sponsored", "hashtag", "tag")):
                    found = _clean_hashtags(HASHTAG.findall(line))
                    if found:
                        add("disclosure_hashtags", found, line)

    for line in raw.splitlines():
        if re.search(r"\b(caption|must say|must include|mention|text)\b", line, re.I):
            quoted = QUOTED.search(line)
            if quoted:
                add("required_caption_text", quoted.group(1).strip(), line)
                break

    if re.search(r"\b(no|without)\s+(watermark|logo|overlay)", lower):
        add("overlay_allowed", False, "no watermark or logo")
    elif re.search(r"\b(overlay|watermark)\b", lower):
        add("overlay_allowed", True, "overlay or watermark mentioned")

    if re.search(r"(one|single|1)\s+(clip|post|submission)\s+per\s+account|unique\s+per\s+account|unique\s+clip", lower):
        add("unique_per_account", True, "one clip per account")
    if re.search(r"(no|not?)\s+(use\s+for\s+)?(ai\s+)?train|do not train|no training", lower):
        add("ai_no_training_required", True, "no AI training")
    for language in LANGUAGES:
        if re.search(rf"\b(in|language[:\s]+)\s*{language}\b", lower):
            add("language", language.capitalize(), f"language: {language}")
            break

    if re.search(r"(no|without)\s+(copyrighted\s+|any\s+)?music|no music", lower):
        add("music_allowed", False, "no music")
    elif re.search(r"music\s+(is\s+)?allowed|use\s+music|trending\s+(audio|sound)", lower):
        add("music_allowed", True, "music allowed")

    if re.search(r"(no|not?)\s+(stories|story)", lower):
        add("story_allowed", False, "no stories")
    elif re.search(r"(stories|story)\s+(are\s+)?allowed|post\s+to\s+stories", lower):
        add("story_allowed", True, "stories allowed")

    if re.search(r"no\s+collab|no\s+collaboration", lower):
        add("collab_allowed", False, "no collab")
    elif re.search(r"collab(oration)?s?\s+(are\s+)?(allowed|ok|okay|welcome)", lower):
        add("collab_allowed", True, "collab allowed")

    match = ENDS.search(raw)
    if match:
        add("ends_at", match.group(1), match.group(0))

    formats = sorted({item.lower() for item in FORMATS.findall(raw)})
    if formats:
        add("allowed_formats", formats, ", ".join(formats))

    unclear: list[str] = []
    for line in raw.splitlines():
        clean = line.strip(" -*•\t")
        if not clean or not OBLIGATION.search(clean):
            continue
        low = clean.lower()
        if not any(source in low or low in source for source in sources):
            unclear.append(clean[:200])
    return {
        "rules": rules,
        "unclear": unclear[:10],
        "note": "Klippd read these rules from the text. Check each one before you save the campaign.",
    }

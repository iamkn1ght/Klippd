"""Submission records and earnings arithmetic.

Rules:
* below the campaign minimum payout a clip pays zero;
* a clip never pays more than the per-clip cap;
* with no rate the estimate is ``None`` (not available), never zero.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..constants import SUBMISSION_STATES
from ..db import to_utc, utcnow
from ..errors import conflict, not_found, unprocessable
from ..models import Campaign, Clip, Submission
from ..schemas import EarningsOut, SubmissionOut


def estimate(campaign: Campaign | None, views: int | None) -> float | None:
    if campaign is None or campaign.rate_per_1k is None or views is None:
        return None
    value = (views / 1000.0) * float(campaign.rate_per_1k)
    if campaign.min_payout is not None and value < float(campaign.min_payout):
        return 0.0
    if campaign.cap_per_clip is not None:
        value = min(value, float(campaign.cap_per_clip))
    return round(value, 2)


def get_submission(db: Session, workspace_id: str, submission_id: str) -> Submission:
    row = db.get(Submission, submission_id)
    if row is None or row.workspace_id != workspace_id:
        raise not_found("Submission")
    return row


def create_submission(db: Session, workspace_id: str, data: dict) -> Submission:
    clip = db.get(Clip, data["clip_id"])
    if clip is None or clip.workspace_id != workspace_id:
        raise not_found("Clip")
    campaign = None
    if data.get("campaign_id"):
        campaign = db.get(Campaign, data["campaign_id"])
        if campaign is None or campaign.workspace_id != workspace_id:
            raise not_found("Campaign")
    elif clip.project_id:
        from ..models import Project

        project = db.get(Project, clip.project_id)
        if project is not None and project.campaign_id:
            campaign = db.get(Campaign, project.campaign_id)
    post_url = data["post_url"].strip()[:1000]
    existing = db.scalar(
        select(Submission).where(Submission.workspace_id == workspace_id, Submission.post_url == post_url)
    )
    if existing is not None:
        raise conflict("duplicate_post", "This post link is already in your submissions.")
    row = Submission(
        workspace_id=workspace_id,
        clip_id=clip.id,
        campaign_id=campaign.id if campaign else None,
        platform=data["platform"].strip().lower()[:40],
        post_url=post_url,
        status=data.get("status") or "pending",
        rejection_reason=data.get("rejection_reason"),
        views=data.get("views"),
        estimated_earnings=estimate(campaign, data.get("views")),
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        # Two requests for the same post link at once. The database holds the guard.
        raise conflict("duplicate_post", "This post link is already in your submissions.") from exc
    return row


def update_submission(db: Session, row: Submission, data: dict) -> Submission:
    campaign = db.get(Campaign, row.campaign_id) if row.campaign_id else None
    if "status" in data and data["status"]:
        if data["status"] not in SUBMISSION_STATES:
            raise unprocessable("bad_submission_status", "Choose a known submission status.")
        row.status = data["status"]
    if "rejection_reason" in data:
        row.rejection_reason = data["rejection_reason"] or None
    if "views" in data:
        row.views = data["views"]
        row.estimated_earnings = estimate(campaign, row.views)
    db.commit()
    return row


def submission_out(db: Session, row: Submission) -> SubmissionOut:
    clip = db.get(Clip, row.clip_id)
    campaign = db.get(Campaign, row.campaign_id) if row.campaign_id else None
    return SubmissionOut(
        id=row.id,
        clip_id=row.clip_id,
        clip_title=clip.title if clip else None,
        campaign_id=row.campaign_id,
        campaign_name=campaign.name if campaign else None,
        platform=row.platform,
        post_url=row.post_url,
        status=row.status,
        rejection_reason=row.rejection_reason,
        views=row.views,
        estimated_earnings=row.estimated_earnings,
        created_at=row.created_at,
    )


def list_submissions(db: Session, workspace_id: str) -> list[Submission]:
    return list(
        db.scalars(
            select(Submission)
            .where(Submission.workspace_id == workspace_id)
            .order_by(Submission.created_at.desc())
        )
    )


def summary(db: Session, workspace_id: str) -> EarningsOut:
    rows = list_submissions(db, workspace_id)
    known = [row for row in rows if row.estimated_earnings is not None]
    total = round(sum(float(row.estimated_earnings) for row in known), 2) if known else None
    pending = round(
        sum(float(row.estimated_earnings or 0) for row in known if row.status != "rejected"), 2
    ) if known else None

    by_campaign: dict[str, dict] = {}
    by_clip: dict[str, dict] = {}
    reasons: dict[str, int] = {}
    near_minimum: list[dict] = []
    for row in rows:
        campaign = db.get(Campaign, row.campaign_id) if row.campaign_id else None
        campaign_name = campaign.name if campaign else "No campaign"
        entry = by_campaign.setdefault(
            campaign_name, {"campaign": campaign_name, "submissions": 0, "views": 0, "estimated": 0.0, "unknown": 0}
        )
        entry["submissions"] += 1
        if row.views is not None:
            entry["views"] += row.views
        if row.estimated_earnings is None:
            entry["unknown"] += 1
        else:
            entry["estimated"] = round(entry["estimated"] + float(row.estimated_earnings), 2)
        clip = db.get(Clip, row.clip_id)
        clip_title = clip.title if clip else row.clip_id
        clip_entry = by_clip.setdefault(
            clip_title, {"clip": clip_title, "submissions": 0, "views": 0, "estimated": 0.0}
        )
        clip_entry["submissions"] += 1
        clip_entry["views"] += row.views or 0
        clip_entry["estimated"] = round(clip_entry["estimated"] + float(row.estimated_earnings or 0), 2)
        if row.status == "rejected" and row.rejection_reason:
            key = row.rejection_reason.strip()[:120]
            reasons[key] = reasons.get(key, 0) + 1
        if (
            campaign is not None
            and campaign.min_payout is not None
            and row.views is not None
            and row.estimated_earnings == 0.0
            and campaign.rate_per_1k
        ):
            needed = int(float(campaign.min_payout) / float(campaign.rate_per_1k) * 1000)
            near_minimum.append(
                {
                    "submission_id": row.id,
                    "clip": clip_title,
                    "views": row.views,
                    "views_needed": max(0, needed),
                    "min_payout": campaign.min_payout,
                }
            )

    # Last 7 days and the best clip by views, both from logged submissions only.
    week_start = utcnow() - timedelta(days=7)
    week_known = [
        row
        for row in known
        if to_utc(row.created_at) is not None and to_utc(row.created_at) >= week_start
    ]
    week_total = round(sum(float(row.estimated_earnings) for row in week_known), 2) if week_known else None
    best_clip: dict | None = None
    for row in rows:
        if row.views is None:
            continue
        if best_clip is None or row.views > best_clip["views"]:
            clip = db.get(Clip, row.clip_id)
            best_clip = {
                "submission_id": row.id,
                "clip": clip.title if clip else row.clip_id,
                "views": row.views,
                "estimated": row.estimated_earnings,
            }

    # Duplicate guard: a clip with more than one post needs a person to check it.
    grouped: dict[str, list[Submission]] = {}
    for row in rows:
        grouped.setdefault(row.clip_id, []).append(row)
    duplicates: list[dict] = []
    for clip_id, clip_rows in grouped.items():
        if len(clip_rows) < 2:
            continue
        clip = db.get(Clip, clip_id)
        platforms = sorted({item.platform for item in clip_rows})
        duplicates.append(
            {
                "clip_id": clip_id,
                "clip": clip.title if clip else clip_id,
                "submissions": len(clip_rows),
                "platforms": platforms,
                "message": (
                    "This clip has more than one post. Campaigns often allow one post per account. "
                    "Check the brief."
                ),
            }
        )

    note = None
    if rows and not known:
        missing_views = any(row.views is None for row in rows)
        missing_rate = False
        for row in rows:
            campaign = db.get(Campaign, row.campaign_id) if row.campaign_id else None
            if campaign is None or campaign.rate_per_1k is None:
                missing_rate = True
        if missing_views and missing_rate:
            note = "Add a campaign rate and a view count before Klippd can estimate earnings."
        elif missing_views:
            note = "Add a view count to each logged post, then Klippd can estimate earnings."
        else:
            note = "No campaign has a rate, so Klippd cannot estimate earnings. Set a rate per 1,000 views."
    return EarningsOut(
        total_estimated=total,
        pending=pending,
        submissions=len(rows),
        by_campaign=sorted(by_campaign.values(), key=lambda item: item["estimated"], reverse=True),
        by_clip=sorted(by_clip.values(), key=lambda item: item["estimated"], reverse=True),
        rejection_reasons=[{"reason": key, "count": value} for key, value in sorted(reasons.items(), key=lambda item: -item[1])],
        near_minimum=near_minimum,
        note=note,
        week_total=week_total,
        best_clip=best_clip,
        duplicates=duplicates,
    )

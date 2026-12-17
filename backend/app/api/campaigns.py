"""Campaign presets and the requirement check."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import Principal, current_user, ensure_role, require_role, workspace_for
from ..models import Campaign, Clip, User
from ..schemas import (
    BriefDraftOut,
    BriefTextIn,
    CampaignIn,
    CampaignOut,
    RequirementsOut,
)
from ..services import campaigns as campaign_service
from ..services import clips as clip_service

router = APIRouter()


@router.get("/workspaces/{workspace_id}/campaigns", response_model=list[CampaignOut])
def list_campaigns(
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> list[CampaignOut]:
    rows = campaign_service.list_campaigns(db, principal.workspace.id)
    return [CampaignOut.from_row(row) for row in rows]


@router.post("/workspaces/{workspace_id}/campaigns", response_model=CampaignOut, status_code=201)
def create_campaign(
    payload: CampaignIn,
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> CampaignOut:
    row = campaign_service.create_campaign(db, principal.workspace.id, payload.model_dump())
    return CampaignOut.from_row(row)


@router.post("/workspaces/{workspace_id}/campaigns/brief-preview", response_model=BriefDraftOut)
def preview_brief(
    payload: BriefTextIn,
    principal: Principal = Depends(require_role("admin")),
) -> BriefDraftOut:
    """Read rules from pasted brief text. Nothing is saved; the user confirms each rule."""
    _ = principal
    return BriefDraftOut(**campaign_service.parse_brief(payload.text))


@router.get("/workspaces/{workspace_id}/campaigns/{campaign_id}", response_model=CampaignOut)
def get_campaign(
    campaign_id: str,
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
) -> CampaignOut:
    row = campaign_service.get_campaign(db, principal.workspace.id, campaign_id)
    return CampaignOut.from_row(row)


@router.patch("/workspaces/{workspace_id}/campaigns/{campaign_id}", response_model=CampaignOut)
def update_campaign(
    campaign_id: str,
    payload: CampaignIn,
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> CampaignOut:
    row = campaign_service.get_campaign(db, principal.workspace.id, campaign_id)
    row = campaign_service.update_campaign(db, row, payload.model_dump())
    return CampaignOut.from_row(row)


@router.delete("/workspaces/{workspace_id}/campaigns/{campaign_id}", status_code=204)
def delete_campaign(
    campaign_id: str,
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> None:
    row = campaign_service.get_campaign(db, principal.workspace.id, campaign_id)
    campaign_service.delete_campaign(db, row)


@router.get("/clips/{clip_id}/requirements", response_model=RequirementsOut)
def clip_requirements(
    clip_id: str,
    caption: str | None = Query(default=None, max_length=2200),
    platform: str | None = Query(default=None, max_length=40),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RequirementsOut:
    clip = db.get(Clip, clip_id)
    if clip is None:
        from ..errors import not_found

        raise not_found("Clip")
    principal = workspace_for(db, user, clip.workspace_id)
    ensure_role(principal, "viewer")
    campaign: Campaign | None = None
    if clip.project_id:
        from ..models import Project

        project = db.get(Project, clip.project_id)
        campaign = db.get(Campaign, project.campaign_id) if project and project.campaign_id else None
    return campaign_service.check_requirements(db, clip, campaign, caption=caption, platform=platform)

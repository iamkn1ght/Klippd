"""Extra checks that only run on PostgreSQL (the gate catches what SQLite hides)."""

from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError

from app.db import SessionLocal, engine
from app.models import Submission
from test_campaigns import make_campaign, make_clip

pytestmark = pytest.mark.skipif(
    engine.dialect.name != "postgresql",
    reason="Postgres-only gate. Run with: bash backend/scripts/test_postgres.sh",
)


def test_submission_post_link_is_unique_in_the_database(client, account):
    campaign = make_campaign(client, account)
    project = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/projects",
        json={"title": "Unique link project", "campaign_id": campaign["id"]},
        headers=account["headers"],
    ).json()
    clip_id = make_clip(account, project["id"])
    created = client.post(
        f"/api/v1/workspaces/{account['workspace_id']}/submissions",
        json={
            "clip_id": clip_id,
            "campaign_id": campaign["id"],
            "platform": "tiktok",
            "post_url": "https://example.test/race",
        },
        headers=account["headers"],
    )
    assert created.status_code == 201, created.text

    # A second writer that skipped the API check must be stopped by the database.
    db = SessionLocal()
    try:
        db.add(
            Submission(
                workspace_id=account["workspace_id"],
                clip_id=clip_id,
                campaign_id=campaign["id"],
                platform="youtube",
                post_url="https://example.test/race",
                status="pending",
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
    finally:
        db.close()

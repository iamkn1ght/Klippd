"""Reviews: permissions, moderation, escaping, cache and the hidden state."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select

from app.db import SessionLocal
from app.errors import forbidden
from app.models import AuditLog, Review, User
from app.ratelimit import limiter

ROOT = Path(__file__).resolve().parents[2]


def make_staff(account: dict) -> None:
    db = SessionLocal()
    try:
        user = db.get(User, account["user"]["id"])
        user.is_staff = True
        db.commit()
    finally:
        db.close()


def mark_exported(account: dict) -> None:
    db = SessionLocal()
    try:
        db.add(
            AuditLog(
                workspace_id=account["workspace_id"],
                actor_user_id=account["user"]["id"],
                action="project.exported",
                resource_type="project",
                resource_id="test-project",
                metadata_json="{}",
            )
        )
        db.commit()
    finally:
        db.close()


def payload(**overrides) -> dict:
    data = {
        "name": "Amina W.",
        "descriptor": "Campaign clipper, Nairobi",
        "rating": 5,
        "text": "Klippd cut a 40 minute recording into clips I could post the same day.",
        "consent_publish": True,
        "consent_show_name": True,
    }
    data.update(overrides)
    return data


def test_review_needs_sign_in_and_an_export(client, account):
    anonymous = client.post("/api/v1/reviews", json=payload())
    assert anonymous.status_code == 401
    assert client.get("/api/v1/reviews/mine").status_code == 401

    mine = client.get("/api/v1/reviews/mine", headers=account["headers"])
    assert mine.status_code == 200
    assert mine.json() == {"eligible": False, "review": None}

    refused = client.post("/api/v1/reviews", json=payload(), headers=account["headers"])
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "export_required"

    # A real export pack download records the proof.
    workspace = account["workspace_id"]
    project = client.post(
        f"/api/v1/workspaces/{workspace}/projects",
        json={"title": "Export for review"},
        headers=account["headers"],
    ).json()
    exported = client.get(
        f"/api/v1/workspaces/{workspace}/projects/{project['id']}/export-pack",
        headers=account["headers"],
    )
    assert exported.status_code == 200, exported.text
    mine = client.get("/api/v1/reviews/mine", headers=account["headers"])
    assert mine.json()["eligible"] is True

    db = SessionLocal()
    try:
        row = db.scalar(
            select(AuditLog).where(
                AuditLog.actor_user_id == account["user"]["id"],
                AuditLog.action == "project.exported",
            )
        )
        assert row is not None
    finally:
        db.close()


def test_review_consent_and_validation(client, account):
    mark_exported(account)
    no_consent = client.post(
        "/api/v1/reviews", json=payload(consent_publish=False), headers=account["headers"]
    )
    assert no_consent.status_code == 400
    assert no_consent.json()["error"]["code"] == "consent_required"

    short = client.post("/api/v1/reviews", json=payload(text="short"), headers=account["headers"])
    assert short.status_code == 422
    blank = client.post("/api/v1/reviews", json=payload(name="   "), headers=account["headers"])
    assert blank.status_code == 422
    bad_rating = client.post("/api/v1/reviews", json=payload(rating=6), headers=account["headers"])
    assert bad_rating.status_code == 422
    long_name = client.post("/api/v1/reviews", json=payload(name="x" * 81), headers=account["headers"])
    assert long_name.status_code == 422


def test_review_moderation_public_list_and_audit(client, account):
    mark_exported(account)
    created = client.post("/api/v1/reviews", json=payload(), headers=account["headers"])
    assert created.status_code == 201, created.text
    review = created.json()
    assert review["status"] == "pending"

    # Pending reviews never reach the public list.
    public = client.get("/api/v1/reviews/public")
    assert public.status_code == 200
    assert public.json() == []
    assert "max-age=60" in public.headers["cache-control"]

    # A normal user cannot moderate.
    assert client.get("/api/v1/admin/reviews", headers=account["headers"]).status_code == 403
    assert (
        client.patch(
            f"/api/v1/admin/reviews/{review['id']}",
            json={"status": "approved"},
            headers=account["headers"],
        ).status_code
        == 403
    )

    make_staff(account)
    listed = client.get("/api/v1/admin/reviews", headers=account["headers"])
    assert listed.status_code == 200
    assert listed.json()[0]["text"] == review["text"]
    assert listed.json()[0]["user_email"] == "creator@example.com"

    rejected = client.patch(
        f"/api/v1/admin/reviews/{review['id']}",
        json={"status": "rejected"},
        headers=account["headers"],
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert client.get("/api/v1/reviews/public").json() == []

    # Sending the review again puts it back in the queue.
    again = client.post("/api/v1/reviews", json=payload(text="A new version of my review text."), headers=account["headers"])
    assert again.status_code == 201
    assert again.json()["status"] == "pending"

    approved = client.patch(
        f"/api/v1/admin/reviews/{review['id']}",
        json={"status": "approved"},
        headers=account["headers"],
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["decided_by"] == account["user"]["id"]
    assert approved.json()["decided_at"]

    public = client.get("/api/v1/reviews/public")
    assert public.status_code == 200
    rows = public.json()
    assert len(rows) == 1
    assert rows[0]["name"] == "Amina W."
    assert rows[0]["descriptor"] == "Campaign clipper, Nairobi"
    assert rows[0]["rating"] == 5
    assert rows[0]["text"] == "A new version of my review text."

    db = SessionLocal()
    try:
        actions = [
            row.action
            for row in db.scalars(select(AuditLog).where(AuditLog.resource_id == review["id"]))
        ]
        assert "review.rejected" in actions
        assert "review.approved" in actions
        audit_row = db.scalar(
            select(AuditLog).where(
                AuditLog.resource_id == review["id"], AuditLog.action == "review.approved"
            )
        )
        assert audit_row.actor_user_id == account["user"]["id"]
        assert audit_row.workspace_id is None
        assert "pending" in audit_row.metadata_json
    finally:
        db.close()


def test_review_hides_name_without_name_consent(client, account):
    mark_exported(account)
    client.post(
        "/api/v1/reviews",
        json=payload(consent_show_name=False),
        headers=account["headers"],
    )
    make_staff(account)
    review_id = client.get("/api/v1/admin/reviews", headers=account["headers"]).json()[0]["id"]
    client.patch(
        f"/api/v1/admin/reviews/{review_id}",
        json={"status": "approved"},
        headers=account["headers"],
    )
    rows = client.get("/api/v1/reviews/public").json()
    assert len(rows) == 1
    assert rows[0]["name"] is None


def test_review_text_is_plain_and_escaped_at_render(client, account):
    mark_exported(account)
    nasty = '<script>alert("x")</script> I liked it & would use it again.'
    created = client.post(
        "/api/v1/reviews",
        json=payload(name="<b>Sam</b>", descriptor="<i>clipper</i>", text=nasty),
        headers=account["headers"],
    )
    assert created.status_code == 201, created.text
    # Stored as plain text; JSON is data and never HTML.
    assert created.json()["text"] == nasty
    assert created.json()["name"] == "<b>Sam</b>"
    with SessionLocal() as db:
        row = db.get(Review, created.json()["id"])
        assert row.text == nasty
        # Control characters are dropped before storage.
    client.post(
        "/api/v1/reviews",
        json=payload(text="Bad\x00text\x07 with control characters inside."),
        headers=account["headers"],
    )
    with SessionLocal() as db:
        row = db.scalar(select(Review).where(Review.user_id == account["user"]["id"]))
        assert "\x00" not in row.text and "\x07" not in row.text

    # The web app escapes every review field it renders.
    script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "esc(review.name" in script
    assert "esc(review.descriptor" in script
    assert "esc(review.text)" in script
    assert "esc(Number(review.rating))" in script
    # Review fields are never written as raw HTML.
    for field in ("review.text", "review.name", "review.descriptor"):
        assert f"innerHTML = {field}" not in script
        assert f"<p>${{{field}}}" not in script


def test_review_delete_own_and_account_delete_removes_it(client, account):
    mark_exported(account)
    created = client.post("/api/v1/reviews", json=payload(), headers=account["headers"])
    assert created.status_code == 201
    make_staff(account)
    client.patch(
        f"/api/v1/admin/reviews/{created.json()['id']}",
        json={"status": "approved"},
        headers=account["headers"],
    )
    assert len(client.get("/api/v1/reviews/public").json()) == 1

    deleted = client.delete("/api/v1/reviews/mine", headers=account["headers"])
    assert deleted.status_code == 200
    assert client.get("/api/v1/reviews/public").json() == []
    assert client.delete("/api/v1/reviews/mine", headers=account["headers"]).status_code == 404

    # Submit again, then delete the whole account.
    client.post("/api/v1/reviews", json=payload(), headers=account["headers"])
    removed = client.request(
        "DELETE",
        "/api/v1/account",
        json={"password": "correct-horse", "confirm": True},
        headers=account["headers"],
    )
    assert removed.status_code == 200, removed.text
    with SessionLocal() as db:
        assert db.query(Review).filter_by(user_id=account["user"]["id"]).count() == 0
    assert client.get("/api/v1/reviews/public").json() == []


def test_review_rate_limit(client, account):
    mark_exported(account)
    from app.config import get_settings

    settings = get_settings()
    old = (
        settings.rate_limit_enabled,
        settings.rate_limit_review_requests,
        settings.rate_limit_review_window_seconds,
    )
    settings.rate_limit_enabled = True
    settings.rate_limit_review_requests = 2
    settings.rate_limit_review_window_seconds = 3600
    limiter.reset()
    try:
        first = client.post("/api/v1/reviews", json=payload(), headers=account["headers"])
        second = client.post("/api/v1/reviews", json=payload(), headers=account["headers"])
        third = client.post("/api/v1/reviews", json=payload(), headers=account["headers"])
        assert first.status_code == 201, first.text
        assert second.status_code == 201, second.text
        assert third.status_code == 429
        assert third.json()["error"]["code"] == "rate_limited"
        assert third.headers["Retry-After"]
    finally:
        (
            settings.rate_limit_enabled,
            settings.rate_limit_review_requests,
            settings.rate_limit_review_window_seconds,
        ) = old
        limiter.reset()


def test_review_public_endpoint_is_cached_and_respects_consent(client, account):
    mark_exported(account)
    created = client.post("/api/v1/reviews", json=payload(), headers=account["headers"]).json()
    make_staff(account)
    client.patch(
        f"/api/v1/admin/reviews/{created['id']}",
        json={"status": "approved"},
        headers=account["headers"],
    )
    first = client.get("/api/v1/reviews/public")
    assert len(first.json()) == 1

    # Change the row directly, behind the cache. The cached list stays for now.
    with SessionLocal() as db:
        row = db.get(Review, created["id"])
        row.status = "rejected"
        db.commit()
    cached = client.get("/api/v1/reviews/public")
    assert len(cached.json()) == 1

    # After the cache is cleared (any moderation or delete), the row is gone.
    from app.services.reviews import clear_public_cache

    clear_public_cache()
    assert client.get("/api/v1/reviews/public").json() == []

    # An approved row that does not consent to publish stays hidden.
    with SessionLocal() as db:
        row = db.get(Review, created["id"])
        row.status = "approved"
        row.consent_publish = False
        db.commit()
    clear_public_cache()
    assert client.get("/api/v1/reviews/public").json() == []


def test_review_landing_section_is_hidden_when_empty(client, account):
    script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert 'id="landing-reviews"' in script
    assert "async function loadLandingReviews" in script
    # The section is only built when the approved list has rows.
    start = script.index("async function loadLandingReviews")
    body = script[start : start + 1400]
    assert "rows.length === 0) return;" in body
    assert "box.innerHTML =" in body
    # No email address is shown on public pages; contact uses the in-site form.
    for name in ("index.html",):
        html = (ROOT / "web" / name).read_text(encoding="utf-8")
        assert "@" not in "".join(
            line for line in html.splitlines() if "schema.org" not in line and "@context" not in line and "@type" not in line
        )


_ = forbidden

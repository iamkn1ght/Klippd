"""Evaluation set and the usable-clip percentage."""

from __future__ import annotations


def test_evaluation_set_tracks_usable_percent(client, account):
    workspace = account["workspace_id"]
    created = client.post(
        f"/api/v1/workspaces/{workspace}/evaluation",
        json={
            "title": "Licensed interview",
            "source_url": "https://example.test/licensed.mp4",
            "licensed_confirmed": True,
        },
        headers=account["headers"],
    )
    assert created.status_code == 201, created.text
    item = created.json()
    assert item["usable_percent"] is None

    for usable in (True, True, False):
        rated = client.post(
            f"/api/v1/workspaces/{workspace}/evaluation/{item['id']}/ratings",
            json={"usable": usable, "note": "Checked by hand"},
            headers=account["headers"],
        )
        assert rated.status_code == 201, rated.text

    assert rated.json()["ratings"] == 3
    assert rated.json()["usable"] == 2
    assert rated.json()["usable_percent"] == 66.7

    summary = client.get(
        f"/api/v1/workspaces/{workspace}/evaluation/summary", headers=account["headers"]
    ).json()
    assert summary["items"] == 1
    assert summary["usable_percent"] == 66.7

    other = client.post(
        "/api/v1/auth/signup",
        json={"email": "other-quality@example.com", "password": "correct-horse", "display_name": "Other"},
    ).json()
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}
    other_ws = client.get("/api/v1/workspaces", headers=other_headers).json()[0]["workspace"]["id"]
    rated_other = client.post(
        f"/api/v1/workspaces/{other_ws}/evaluation/{item['id']}/ratings",
        json={"usable": False},
        headers=other_headers,
    )
    assert rated_other.status_code == 404

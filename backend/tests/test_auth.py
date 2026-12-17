"""Authentication, workspace scoping and role checks."""

from __future__ import annotations

from conftest import signup


def test_signup_signin_and_me(client):
    data = signup(client)
    me = client.get("/api/v1/auth/me", headers=data["headers"])
    assert me.status_code == 200
    assert me.json()["email"] == "creator@example.com"

    signin = client.post(
        "/api/v1/auth/signin",
        json={"email": "creator@example.com", "password": "correct-horse"},
    )
    assert signin.status_code == 200
    assert signin.json()["access_token"]

    wrong = client.post(
        "/api/v1/auth/signin",
        json={"email": "creator@example.com", "password": "wrong-password"},
    )
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == "unauthorized"


def test_duplicate_email_is_rejected(client):
    signup(client)
    response = client.post(
        "/api/v1/auth/signup",
        json={"email": "creator@example.com", "password": "correct-horse", "display_name": "Two"},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "email_taken"


def test_workspace_isolation(client):
    first = signup(client, email="one@example.com")
    second = signup(client, email="two@example.com")
    workspace = client.get("/api/v1/workspaces", headers=first["headers"]).json()[0]["workspace"]["id"]

    project = client.post(
        f"/api/v1/workspaces/{workspace}/projects",
        json={"title": "Private"},
        headers=first["headers"],
    )
    assert project.status_code == 201

    # The second user must not learn that this workspace exists.
    hidden = client.get(f"/api/v1/workspaces/{workspace}/projects", headers=second["headers"])
    assert hidden.status_code == 404

    hidden_project = client.get(
        f"/api/v1/workspaces/{workspace}/projects/{project.json()['id']}",
        headers=second["headers"],
    )
    assert hidden_project.status_code == 404


def test_requires_authentication(client):
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 401


def test_profile_update(client):
    data = signup(client)
    response = client.patch(
        "/api/v1/auth/me",
        json={"display_name": "New Name", "timezone": "Europe/London"},
        headers=data["headers"],
    )
    assert response.status_code == 200
    assert response.json()["display_name"] == "New Name"
    assert response.json()["timezone"] == "Europe/London"


def test_short_password_rejected(client):
    response = client.post(
        "/api/v1/auth/signup",
        json={"email": "short@example.com", "password": "1234567", "display_name": "Short"},
    )
    assert response.status_code == 422

"""CORS between the Vercel web origin and the API origin.

The web app keeps the session token in localStorage and sends it as
``Authorization: Bearer <token>``. No cookie is used. These tests send an
Origin header that differs from the TestClient host and check the CORS
headers for sign in, chunked upload, status and download.
"""

from __future__ import annotations

from app.config import Settings

WEB_ORIGIN = "http://127.0.0.1:3000"


def test_cors_origins_are_comma_separated_and_accept_the_vercel_domain():
    settings = Settings(
        _env_file=None,
        secret_key="test-secret-key-0123456789-abcdefghijklmnop",
        app_base_url="https://klippd-api.onrender.com/",
        cors_origins="https://klippd-beta.vercel.app/, https://preview.vercel.app",
    )
    assert settings.cors_origin_list == [
        "https://klippd-beta.vercel.app",
        "https://preview.vercel.app",
        "https://klippd-api.onrender.com",
    ]


def test_preflight_allows_chunk_upload_headers_and_methods(client):
    response = client.options(
        "/api/v1/uploads/00000000-0000-0000-0000-000000000000/chunk",
        headers={
            "Origin": WEB_ORIGIN,
            "Access-Control-Request-Method": "PUT",
            "Access-Control-Request-Headers": "authorization, content-type",
        },
    )
    assert response.status_code == 200, response.text
    assert response.headers["access-control-allow-origin"] == WEB_ORIGIN
    allowed_headers = response.headers["access-control-allow-headers"].lower()
    assert "authorization" in allowed_headers and "content-type" in allowed_headers
    assert "PUT" in response.headers["access-control-allow-methods"]


def test_disallowed_origin_gets_no_cors_allow_header(client):
    response = client.options(
        "/api/v1/auth/signin",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert "access-control-allow-origin" not in response.headers


def test_sign_in_chunked_upload_status_and_download_across_origins(client):
    origin = {"Origin": WEB_ORIGIN}

    signup = client.post(
        "/api/v1/auth/signup",
        json={"email": "cors@example.com", "password": "correct-horse-battery"},
        headers=origin,
    )
    assert signup.status_code == 201, signup.text
    assert signup.headers["access-control-allow-origin"] == WEB_ORIGIN

    signin = client.post(
        "/api/v1/auth/signin",
        json={"email": "cors@example.com", "password": "correct-horse-battery"},
        headers=origin,
    )
    assert signin.status_code == 200, signin.text
    assert signin.headers["access-control-allow-origin"] == WEB_ORIGIN
    token = signin.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}", **origin}
    workspace = client.get("/api/v1/workspaces", headers=headers)
    assert workspace.headers["access-control-allow-origin"] == WEB_ORIGIN
    workspace_id = workspace.json()[0]["workspace"]["id"]

    project = client.post(
        f"/api/v1/workspaces/{workspace_id}/projects",
        json={"title": "CORS upload"},
        headers=headers,
    )
    assert project.status_code == 201, project.text
    project_id = project.json()["id"]

    data = b"not-a-real-video-but-a-valid-upload-body"
    init = client.post(
        f"/api/v1/workspaces/{workspace_id}/projects/{project_id}/uploads",
        json={"filename": "clip.mp4", "mime_type": "video/mp4", "size": len(data), "rights_confirmed": True},
        headers=headers,
    )
    assert init.status_code == 201, init.text
    assert init.headers["access-control-allow-origin"] == WEB_ORIGIN
    upload_id = init.json()["upload_id"]
    upload_url = init.json()["upload_url"]
    assert "/api/v1/uploads/" in upload_url
    upload_token = upload_url.split("token=")[-1]

    chunk = client.put(
        f"/api/v1/uploads/{upload_id}/chunk",
        params={"token": upload_token, "offset": 0},
        content=data,
        headers={"Content-Type": "application/octet-stream", **origin},
    )
    assert chunk.status_code == 200, chunk.text
    assert chunk.headers["access-control-allow-origin"] == WEB_ORIGIN
    assert chunk.json()["received_size"] == len(data)

    status = client.get(
        f"/api/v1/uploads/{upload_id}/status",
        params={"token": upload_token},
        headers=origin,
    )
    assert status.status_code == 200, status.text
    assert status.headers["access-control-allow-origin"] == WEB_ORIGIN
    exposed = status.headers["access-control-expose-headers"].lower()
    assert "content-disposition" in exposed and "retry-after" in exposed
    assert status.json()["received_size"] == len(data)

    finalize = client.post(
        f"/api/v1/uploads/{upload_id}/finalize",
        params={"token": upload_token},
        headers=origin,
    )
    assert finalize.status_code == 200, finalize.text
    assert finalize.headers["access-control-allow-origin"] == WEB_ORIGIN
    complete = client.post(
        f"/api/v1/uploads/{upload_id}/complete",
        params={"token": upload_token},
        headers=origin,
    )
    assert complete.status_code == 201, complete.text
    assert complete.headers["access-control-allow-origin"] == WEB_ORIGIN
    asset_id = complete.json()["id"]

    link = client.get(
        f"/api/v1/assets/{asset_id}/download-url",
        headers={"Authorization": f"Bearer {token}", **origin},
    )
    assert link.status_code == 200, link.text
    assert link.headers["access-control-allow-origin"] == WEB_ORIGIN
    download_path = link.json()["url"].split("http://127.0.0.1:8000")[-1]
    download = client.get(download_path, headers=origin)
    assert download.status_code == 200, download.text
    assert download.headers["access-control-allow-origin"] == WEB_ORIGIN
    assert download.content == data
    assert download.headers["x-content-type-options"] == "nosniff"
    assert "content-security-policy" not in download.headers

"""Import safety and resumable upload behaviour."""

from __future__ import annotations

import pytest

from app.services.imports import (
    ImportError_,
    validate_public_url,
    validate_youtube_url,
)


def test_private_addresses_are_blocked():
    for url in (
        "http://127.0.0.1/video.mp4",
        "http://10.0.0.5/video.mp4",
        "http://192.168.1.10/video.mp4",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/video.mp4",
        "file:///etc/passwd",
        "ftp://example.com/video.mp4",
    ):
        with pytest.raises(ImportError_):
            validate_public_url(url)


def test_youtube_links_are_read_for_metadata_only():
    assert validate_youtube_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert validate_youtube_url("https://youtu.be/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    with pytest.raises(ImportError_):
        validate_youtube_url("https://example.com/watch?v=dQw4w9WgXcQ")
    with pytest.raises(ImportError_):
        validate_youtube_url("https://youtube.com/watch")


def test_resumable_upload_continues_from_the_last_offset(client, account):
    workspace = account["workspace_id"]
    project = client.post(
        f"/api/v1/workspaces/{workspace}/projects",
        json={"title": "Resumable upload"},
        headers=account["headers"],
    ).json()
    upload = client.post(
        f"/api/v1/workspaces/{workspace}/projects/{project['id']}/uploads",
        json={
            "filename": "clip.mp4",
            "mime_type": "video/mp4",
            "size": 12,
            "rights_confirmed": True,
        },
        headers=account["headers"],
    )
    assert upload.status_code == 201, upload.text
    body = upload.json()
    token = body["upload_url"].split("token=")[-1]
    base = f"/api/v1/uploads/{body['upload_id']}"

    first = client.put(f"{base}/chunk?token={token}&offset=0", content=b"hello ")
    assert first.status_code == 200, first.text
    assert first.json()["received_size"] == 6

    wrong = client.put(f"{base}/chunk?token={token}&offset=0", content=b"again")
    assert wrong.status_code == 400
    assert wrong.json()["error"]["details"]["expected_offset"] == 6

    status = client.get(f"{base}/status?token={token}").json()
    assert status["received_size"] == 6

    second = client.put(f"{base}/chunk?token={token}&offset=6", content=b"video")
    assert second.status_code == 200
    assert second.json()["received_size"] == 11

    final = client.post(f"{base}/finalize?token={token}")
    assert final.status_code == 200, final.text
    assert final.json()["status"] == "uploaded"

    complete = client.post(f"{base}/complete?token={token}")
    assert complete.status_code == 201, complete.text
    assert complete.json()["asset_type"] == "source_video"

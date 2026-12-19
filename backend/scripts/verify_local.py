"""End-to-end check against a running local server.

Start the API and the worker first. Set KLIPPD_API_BASE_URL and
KLIPPD_APP_BASE_URL to the same base URL when the port is not 8000:
    KLIPPD_API_BASE_URL=http://127.0.0.1:8011 KLIPPD_APP_BASE_URL=http://127.0.0.1:8011 python -m uvicorn app.main:app --host 127.0.0.1 --port 8011
    python -m app.worker

Then run:
    python scripts/verify_local.py --base http://127.0.0.1:8011

It signs up a new user, uploads a generated video, adds a manual transcript,
waits for rendered clips, approves one, and reads analytics, export and
system status. It prints one line per check and exits non-zero on failure.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(condition), detail))
    print(("PASS  " if condition else "FAIL  ") + name + (f"  [{detail}]" if detail and not condition else ""))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8011")
    parser.add_argument("--timeout", type=int, default=120)
    args = parser.parse_args()
    base = args.base.rstrip("/")
    client = httpx.Client(base_url=base, timeout=30)

    health = client.get("/health")
    check("health endpoint", health.status_code == 200 and health.json().get("status") == "ok")
    ready = client.get("/health/ready")
    check("readiness reports the database", ready.status_code == 200 and ready.json().get("database") == "ok")

    page = client.get("/")
    check("web app is served at /", page.status_code == 200 and "Klippd" in page.text)
    check("web assets load", client.get("/app.js").status_code == 200 and client.get("/styles.css").status_code == 200)

    stamp = int(time.time())
    signup = client.post(
        "/api/v1/auth/signup",
        json={
            "email": f"local-{stamp}@example.com",
            "password": "correct-horse-battery",
            "display_name": "Local Check",
            "workspace_name": "Local Check",
        },
    )
    check("sign up", signup.status_code == 201, signup.text[:200])
    token = signup.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    workspaces = client.get("/api/v1/workspaces", headers=headers).json()
    workspace = workspaces[0]["workspace"]["id"]
    check("workspace created", bool(workspace))

    project = client.post(
        f"/api/v1/workspaces/{workspace}/projects",
        json={"title": "Local verification", "description": "Generated test video"},
        headers=headers,
    )
    check("create project", project.status_code == 201, project.text[:200])
    project_id = project.json()["id"]
    patched = client.patch(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}",
        json={"settings": {"target_clips": 5, "min_clip_seconds": 5, "max_clip_seconds": 9}},
        headers=headers,
    )
    check("update project settings", patched.status_code == 200, patched.text[:300])

    with tempfile.TemporaryDirectory() as tmp:
        video = Path(tmp) / "source.mp4"
        made = subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
                "-t", "16", "-c:v", "libx264", "-preset", "ultrafast",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(video),
            ],
            capture_output=True,
        )
        check("ffmpeg can make a test video", made.returncode == 0, made.stderr.decode()[-200:])
        data = video.read_bytes()

    upload = client.post(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}/uploads",
        json={"filename": "source.mp4", "mime_type": "video/mp4", "size": len(data), "rights_confirmed": True},
        headers=headers,
    )
    check("start upload", upload.status_code == 201, upload.text[:200])
    upload_body = upload.json()
    from urllib.parse import urlsplit

    parts = urlsplit(upload_body["upload_url"])
    content_path = parts.path + ("?" + parts.query if parts.query else "")
    put = client.put(content_path, content=data, headers={"Content-Type": "video/mp4"})
    check("send the file", put.status_code == 200, put.text[:200])
    token_value = content_path.split("token=")[-1]
    complete = client.post(f"/api/v1/uploads/{upload_body['upload_id']}/complete?token={token_value}")
    check("complete upload", complete.status_code == 201, complete.text[:200])

    deadline = time.time() + args.timeout
    state = ""
    while time.time() < deadline:
        project_now = client.get(f"/api/v1/workspaces/{workspace}/projects/{project_id}", headers=headers).json()
        state = project_now["status"]
        if state in {"failed", "ready_for_review"} or project_now.get("error_code"):
            break
        time.sleep(2)
    check("probe and audio run in the worker", state not in {"draft", "importing"}, state)
    project_now = client.get(f"/api/v1/workspaces/{workspace}/projects/{project_id}", headers=headers).json()
    check(
        "missing speech key is reported honestly",
        project_now.get("error_code") == "provider_not_configured",
        str(project_now.get("error_code")),
    )

    lines = [
        "This is the first complete idea about building a product.",
        "The most important part is that you must listen to your users.",
        "Because they will tell you what is wrong in the first week.",
        "Here is the second idea, and it is about simple design.",
        "Never add a feature that you cannot explain in one sentence.",
        "The truth is that shipping early teaches you more than planning.",
        "Finally, measure what people actually do, not what they say.",
        "That is the whole lesson for today, so thank you for listening.",
    ]
    segments = [
        {"start_ms": index * 1900, "end_ms": index * 1900 + 1500, "text": line}
        for index, line in enumerate(lines)
    ]
    transcript = client.post(
        f"/api/v1/workspaces/{workspace}/projects/{project_id}/transcript",
        json={"segments": segments, "language": "en"},
        headers=headers,
    )
    check("accept a manual transcript", transcript.status_code == 201, transcript.text[:200])

    clips: list[dict] = []
    while time.time() < deadline:
        clips = client.get(f"/api/v1/workspaces/{workspace}/projects/{project_id}/clips", headers=headers).json()
        if clips and all(clip["rendered_asset_id"] for clip in clips):
            break
        time.sleep(3)
    check("clips generated", len(clips) > 0, f"{len(clips)} clips")
    check("clips rendered with a real file", bool(clips) and all(clip["rendered_asset_id"] for clip in clips))

    if clips:
        clip = clips[0]
        url = client.get(f"/api/v1/assets/{clip['rendered_asset_id']}/download-url", headers=headers).json()["url"]
        media = httpx.get(url, timeout=60)
        check("rendered clip is downloadable", media.status_code == 200 and len(media.content) > 1000, str(media.status_code))
        approved = client.post(
            f"/api/v1/clips/{clip['id']}/approve", json={"confirm": True}, headers=headers
        )
        check("approve a clip", approved.status_code == 200 and approved.json()["status"] == "approved", approved.text[:200])

        platforms = client.get(f"/api/v1/workspaces/{workspace}/social-platforms", headers=headers).json()
        check(
            "unconfigured platforms are listed honestly",
            all(item["configured"] is False for item in platforms) and len(platforms) >= 2,
        )
        publish = client.post(
            f"/api/v1/clips/{clip['id']}/publish-confirmations",
            json={
                "connection_id": "00000000-0000-0000-0000-000000000000",
                "post_text": "test",
                "hashtags": [],
                "confirm": True,
            },
            headers=headers,
        )
        check("publishing needs a real connection", publish.status_code == 404, str(publish.status_code))

    summary = client.get(f"/api/v1/workspaces/{workspace}/analytics/overview", headers=headers)
    check("analytics overview answers", summary.status_code == 200)
    export = client.get(f"/api/v1/workspaces/{workspace}/export", headers=headers)
    check("workspace export works", export.status_code == 200 and b"klippd-workspace-export" in export.content)
    status = client.get(f"/api/v1/workspaces/{workspace}/system/status", headers=headers)
    check("system status works", status.status_code == 200 and status.json()["workers"]["active"] >= 1,
          status.text[:200])
    jobs = client.get(f"/api/v1/workspaces/{workspace}/system/jobs", headers=headers)
    check("job list works", jobs.status_code == 200 and len(jobs.json()) >= 4)

    failed = [name for name, ok, _ in CHECKS if not ok]
    print(f"\n{len(CHECKS) - len(failed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()

"""Test configuration: temporary database, storage and provider fakes."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

TMP_ROOT = Path(tempfile.mkdtemp(prefix="klippd-tests-"))

os.environ.setdefault("KLIPPD_APP_ENV", "test")
# Set KLIPPD_TEST_DATABASE_URL to run the same suite on PostgreSQL (see scripts/test_postgres.sh).
TEST_DATABASE_URL = os.environ.get("KLIPPD_TEST_DATABASE_URL")
if TEST_DATABASE_URL:
    os.environ["KLIPPD_DATABASE_URL"] = TEST_DATABASE_URL
else:
    os.environ["KLIPPD_DATABASE_URL"] = f"sqlite:///{TMP_ROOT.as_posix()}/test.db"
os.environ["KLIPPD_DATA_DIR"] = str(TMP_ROOT)
os.environ["KLIPPD_SECRET_KEY"] = "test-secret-key-0123456789-abcdefghijklmnop"
os.environ["KLIPPD_STORAGE_PROVIDER"] = "local"
os.environ["KLIPPD_TRANSCRIPTION_PROVIDER"] = "stub"
os.environ["KLIPPD_MAX_UPLOAD_MB"] = "100"
os.environ["KLIPPD_ACCESS_TOKEN_TTL_MINUTES"] = "60"
os.environ["KLIPPD_RATE_LIMIT_ENABLED"] = "false"
os.environ["KLIPPD_RETENTION_DAYS"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, SessionLocal, engine, init_db  # noqa: E402
from app.main import app as application  # noqa: E402
from app.providers.analysis import set_analyzer  # noqa: E402
from app.providers.social.base import (  # noqa: E402
    AccountInfo,
    AccountSnapshot,
    Capabilities,
    MetricSnapshot,
    PostStatus,
    PublishResult,
    SocialProvider,
    TokenSet,
)
from app.providers.social.registry import (  # noqa: E402
    clear_provider_overrides,
    set_provider_override,
)
from app.providers.transcription import (  # noqa: E402
    TranscriptionResult,
    set_transcription_provider,
)


class FakeTranscriber:
    """Deterministic transcript for pipeline tests only."""

    name = "test-fixture"

    def __init__(self) -> None:
        self.calls = 0

    def transcribe(self, audio_path: Path) -> TranscriptionResult:
        self.calls += 1
        sentences = [
            "This is the first complete idea about building a product.",
            "The most important part is that you must listen to your users.",
            "Because they will tell you what is wrong in the first week.",
            "Here is the second idea, and it is about simple design.",
            "Never add a feature that you cannot explain in one sentence.",
            "The truth is that shipping early teaches you more than planning.",
            "Finally, measure what people actually do, not what they say.",
            "That is the whole lesson for today, so thank you for listening.",
        ]
        segments = []
        start = 0
        for sentence in sentences:
            end = start + 1400
            segments.append({"start_ms": start, "end_ms": end, "text": sentence})
            start = end + 100
        return TranscriptionResult(segments=segments, language="en", provider=self.name)


class FakeProvider(SocialProvider):
    key = "tiktok"
    display_name = "TikTok (test)"
    docs_url = "https://example.test/docs"

    def __init__(self) -> None:
        self.published: list[dict] = []
        self.posts: dict[str, dict] = {}
        self.metric_values = {"views": 1200, "likes": 90, "comments": 5, "shares": 3}
        self.fail_publish = False
        self.fail_with_network = False

    @property
    def is_configured(self) -> bool:
        return True

    @property
    def setup_message(self) -> str | None:
        return None

    def capabilities(self) -> Capabilities:
        return Capabilities(
            can_publish=True,
            publish_mode="direct",
            supports_scheduling=True,
            supports_post_metrics=True,
            supports_account_metrics=True,
            post_metrics=["views", "likes", "comments", "shares"],
            account_metrics=["follower_count"],
            character_limit=2200,
            requires_app_review=False,
            notes=["Test platform."],
        )

    def authorization_url(self, *, state: str, code_challenge: str, redirect_uri: str) -> str:
        assert code_challenge
        return f"https://example.test/authorize?state={state}"

    def exchange_code(self, *, code: str, code_verifier: str, redirect_uri: str):
        assert code_verifier
        if code != "good-code":
            from app.providers.social.base import ProviderError

            raise ProviderError("bad_code", "The test code was rejected.")
        tokens = TokenSet(
            access_token="access-token-123",
            refresh_token="refresh-token-456",
            expires_at=datetime.now(timezone.utc) + timedelta(hours=2),
            scopes=["user.info.basic", "video.publish"],
        )
        account = AccountInfo(
            provider_account_id="account-1",
            handle="@klippd_test",
            display_name="Klippd Test",
            account_type="creator",
        )
        return tokens, account

    def refresh_tokens(self, refresh_token: str) -> TokenSet:
        return TokenSet(
            access_token="access-token-refreshed",
            refresh_token=refresh_token,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=2),
            scopes=["user.info.basic", "video.publish"],
        )

    def publish_video(self, *, access_token: str, media_path: Path, title: str, options: dict) -> PublishResult:
        assert media_path.is_file(), "the rendered clip must exist"
        if self.fail_with_network:
            from app.providers.social.base import ProviderError

            raise ProviderError("network_error", "The platform did not answer.", retryable=True)
        if self.fail_publish:
            return PublishResult(status="failed", detail="The platform rejected the video.")
        platform_post_id = f"post-{len(self.published) + 1}"
        self.published.append({"post_id": platform_post_id, "title": title})
        self.posts[platform_post_id] = {"state": "published", "views": 1200}
        return PublishResult(
            status="published",
            platform_post_id=platform_post_id,
            post_url=f"https://example.test/video/{platform_post_id}",
            request_id="req-1",
            raw={"accepted": True},
        )

    def fetch_post_status(self, *, access_token: str, platform_post_id: str) -> PostStatus:
        entry = self.posts.get(platform_post_id, {})
        return PostStatus(
            state=entry.get("state", "published"),
            platform_post_id=platform_post_id,
            post_url=f"https://example.test/video/{platform_post_id}",
        )

    def fetch_post_metrics(self, *, access_token: str, platform_post_id: str) -> MetricSnapshot:
        return MetricSnapshot(
            values=dict(self.metric_values),
            unavailable=["saves", "impressions", "reach"],
            raw={"ok": True},
        )

    def fetch_account_metrics(self, *, access_token: str) -> AccountSnapshot:
        return AccountSnapshot(values={"follower_count": 4321}, unavailable=["reach"])

    def revoke(self, *, access_token: str) -> None:
        return None


@pytest.fixture(scope="session", autouse=True)
def _database():
    init_db()
    yield
    engine.dispose()
    shutil.rmtree(TMP_ROOT, ignore_errors=True)


@pytest.fixture(autouse=True)
def clean_database():
    # Use one committed transaction so this also works on PostgreSQL
    # (where DDL is transactional and an open transaction is rolled back).
    with engine.begin() as connection:
        Base.metadata.drop_all(bind=connection)
        Base.metadata.create_all(bind=connection)
    storage = TMP_ROOT / "storage"
    if storage.exists():
        shutil.rmtree(storage, ignore_errors=True)
    (TMP_ROOT / "work").mkdir(parents=True, exist_ok=True)
    from app.services.reviews import clear_public_cache

    clear_public_cache()
    yield


@pytest.fixture
def client() -> TestClient:
    with TestClient(application) as test_client:
        yield test_client


@pytest.fixture
def fake_transcriber():
    fake = FakeTranscriber()
    set_transcription_provider(fake)
    yield fake
    set_transcription_provider(None)


@pytest.fixture
def fake_provider():
    fake = FakeProvider()
    set_provider_override(fake)
    yield fake
    clear_provider_overrides()


def signup(client: TestClient, email: str = "creator@example.com", password: str = "correct-horse") -> dict:
    response = client.post(
        "/api/v1/auth/signup",
        json={"email": email, "password": password, "display_name": "Creator"},
    )
    assert response.status_code == 201, response.text
    payload = response.json()
    return {
        "token": payload["access_token"],
        "headers": {"Authorization": f"Bearer {payload['access_token']}"},
        "user": payload["user"],
        "workspace_id": "unknown",
    }


@pytest.fixture
def account(client: TestClient) -> dict:
    data = signup(client)
    workspaces = client.get("/api/v1/workspaces", headers=data["headers"]).json()
    data["workspace_id"] = workspaces[0]["workspace"]["id"]
    return data


# ------------------------------------------------------------------ media
SAMPLE_VIDEO: Path | None = None


def sample_video() -> Path:
    """Create one small real video with FFmpeg for pipeline tests."""
    global SAMPLE_VIDEO
    if SAMPLE_VIDEO is not None and SAMPLE_VIDEO.is_file():
        return SAMPLE_VIDEO
    path = TMP_ROOT / "sample.mp4"
    command = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
        "-t", "12", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest", str(path),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        pytest.skip(f"FFmpeg is not available: {result.stderr[-200:]}")
    SAMPLE_VIDEO = path
    return path


def create_project_with_video(client: TestClient, account: dict, *, target_clips: int = 5) -> dict:
    headers = account["headers"]
    workspace = account["workspace_id"]
    project = client.post(
        f"/api/v1/workspaces/{workspace}/projects",
        json={"title": "Test project", "description": "Pipeline test"},
        headers=headers,
    ).json()
    patched = client.patch(
        f"/api/v1/workspaces/{workspace}/projects/{project['id']}",
        json={
            "settings": {
                "target_clips": target_clips,
                "min_clip_seconds": 5,
                "max_clip_seconds": 9,
                "aspect_ratio": "9:16",
            }
        },
        headers=headers,
    )
    assert patched.status_code == 200, patched.text
    video = sample_video()
    data = video.read_bytes()
    upload = client.post(
        f"/api/v1/workspaces/{workspace}/projects/{project['id']}/uploads",
        json={
            "filename": "sample.mp4",
            "mime_type": "video/mp4",
            "size": len(data),
            "rights_confirmed": True,
        },
        headers=headers,
    )
    assert upload.status_code == 201, upload.text
    upload_body = upload.json()
    url = upload_body["upload_url"]
    path = url.split("http://testserver")[-1] if url.startswith("http") else url
    put = client.put(path, content=data, headers={"Content-Type": "video/mp4"})
    assert put.status_code == 200, put.text
    token = url.split("token=")[-1]
    complete = client.post(
        f"/api/v1/uploads/{upload_body['upload_id']}/complete?token={token}"
    )
    assert complete.status_code == 201, complete.text
    return {"project": project, "asset": complete.json(), "workspace": workspace}


def drain_jobs(max_jobs: int = 40) -> int:
    """Run worker jobs until the queue is empty."""
    from app.worker import run_once

    processed = 0
    for _ in range(max_jobs):
        db = SessionLocal()
        try:
            if not run_once(db):
                break
            processed += 1
        finally:
            db.close()
    return processed

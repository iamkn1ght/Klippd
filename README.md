# Klippd

AI video clipping, approval, publishing and analytics.

One long video goes in. The system transcribes it, proposes short vertical
clips, renders them, and waits for a human to approve. Only approved clips can
be published. Analytics come from the platform APIs and stay empty where the
platform does not expose a value.

This repository holds the API, the worker and the web app. The build
specification is in `Klippd_Claude_Build_Instruction_Pack.md`. The plan and
status are in `recap.md`.

---

## What works now

| Area | State |
| --- | --- |
| Accounts, sign in, workspaces and roles | Working |
| Project and upload flow with signed upload links | Working |
| Video probe, audio extraction, transcription step | Working (speech provider needs a key; a manual transcript is accepted) |
| Highlight detection and candidate ranking | Working (deterministic heuristic) |
| Vertical rendering with captions | Working (FFmpeg) |
| Review queue, edit, approve, reject, bulk actions | Working |
| Approval invalidation after a material edit | Working |
| Social connections with OAuth, encrypted tokens | Working; TikTok and YouTube need app credentials |
| Publishing: preview, confirmation, queue, two modes, reconcile | Working, needs a configured platform |
| Analytics sync, snapshots, honest gaps, CSV export | Working, needs a connected account |
| Rate limits on auth, upload, publish and sync endpoints | Working |
| Monitoring: queue depth, worker heartbeat, sync freshness | Working |
| Privacy: workspace and account export, project purge, account delete | Working |
| Retention and backup commands | Working (run them by hand) |
| Web app: all screens | Working |
| Staff Admin area: queue, workers, failed jobs, user lookup, staff flag | Working |
| Resumable uploads (chunked, resumes from the last offset) | Working |
| Import: direct URL (private IPs blocked), Google Drive picker, YouTube metadata | Working, Drive needs keys |
| Campaign presets and the requirement checker | Working |
| Overlay burn-in during render | Working |
| Export pack (zip with clips, captions, rule results) | Working |
| Submissions and earnings with minimum and cap rules | Working |
| Quality evaluation set with a usable-clip percentage | Working |
| Design tokens, light and dark mode, glass layers | Working |
| PostgreSQL and MinIO via Docker Compose | Working (config only) |

Not built: billing, a scheduling calendar, team approval flows, LLM-based
highlight scoring, true S3 multipart for resumable uploads. A chunked upload is
spooled on the server and moved into storage on finalize.

---

## Requirements

- Python 3.12 or newer
- FFmpeg and ffprobe on the PATH
- SQLite for local work, PostgreSQL for production

## Setup

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r backend/requirements.txt   # Windows
# source .venv/bin/activate && pip install -r backend/requirements.txt   # macOS or Linux

cd backend
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"   # put this in KLIPPD_SECRET_KEY
python -m alembic upgrade head
```

## Run

API and web app:

```bash
cd backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Worker (second terminal):

```bash
cd backend
python -m app.worker
```

Open `http://127.0.0.1:8000` and create an account. The API docs are at
`http://127.0.0.1:8000/api/docs`.

Run one job and exit (CI or a manual retry):

```bash
python -m app.worker --once
```

The web app is plain HTML, CSS and JavaScript in `web/`, served by FastAPI. It
has no build step and no package install.

## Create a user from the command line

```bash
cd backend
python scripts/create_user.py you@example.com "a-strong-password" "My workspace"
```

## Staff access to the Admin area

Normal users never see server state. A staff user sees `/admin` in the web app
and the `/api/v1/admin/*` routes.

```bash
cd backend
python scripts/make_staff.py you@example.com          # grant
python scripts/make_staff.py you@example.com --remove # revoke
```

The staff flag is a server role, not a workspace role. It is separate from
owner, admin, editor, reviewer and viewer.

## Check a local install

With the API and worker running:

```bash
cd backend
python scripts/verify_local.py --base http://127.0.0.1:8000
```

It signs up a new user, uploads a generated video, adds a manual transcript,
waits for the rendered clips, approves one, and reads analytics, export and
system status. It prints one line per check.

## Environment variables

All variables start with `KLIPPD_`. See `backend/.env.example`.

| Group | Key | Meaning |
| --- | --- | --- |
| App | `APP_ENV`, `APP_BASE_URL`, `API_BASE_URL`, `SECRET_KEY`, `CORS_ORIGINS` | Core settings. The server refuses the default secret in production. |
| Database | `DATABASE_URL` | SQLite path locally, PostgreSQL URL in production. |
| Storage | `STORAGE_PROVIDER`, `DATA_DIR`, `STORAGE_*` | `local` writes to disk. `s3`, `r2` or `minio` use S3-compatible storage with SigV4. |
| Media | `FFMPEG_BIN`, `FFPROBE_BIN` | Tool names or full paths. |
| AI | `TRANSCRIPTION_PROVIDER`, `TRANSCRIPTION_API_KEY`, `TRANSCRIPTION_MODEL` | `stub` returns nothing and fails the step with a clear message. `openai` is implemented. |
| Social | `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`, `TIKTOK_REDIRECT_URI` | Required for a real TikTok connection. |
| Social | `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REDIRECT_URI` | Required for a real YouTube connection. |
| Jobs | `WORKER_POLL_SECONDS`, `WORKER_NAME`, `JOB_MAX_ATTEMPTS`, `JOB_RETRY_BASE_SECONDS` | Worker behaviour. |
| Limits | `RATE_LIMIT_*` | Sliding window limits per client address. On by default. |
| Retention | `RETENTION_DAYS`, `RETENTION_JOB_DAYS`, `RETENTION_AUDIT_LOG_DAYS` | 0 turns a rule off. |
| Import | `GOOGLE_CLIENT_ID`, `GOOGLE_API_KEY`, `GOOGLE_PROJECT_NUMBER` | Public browser keys for the Google Drive picker. |
| Import | `YOUTUBE_API_KEY` | Reads YouTube title, thumbnail and chapters. Metadata only. |
| Tests | `FAKE_PROVIDER_ENABLED`, `FAKE_PROVIDER_MODE` | Test-only fake platform. Production refuses to start with it on. |

## How the pipeline runs

1. `POST /projects/{id}/uploads` returns a signed upload link (2 hour expiry).
2. `PUT` the file to that link, then `POST /uploads/{id}/complete`.
3. The worker runs: `probe_asset` → `extract_audio` → `transcribe` → `analyse` → `render_clip` (one job per clip).
4. Each stage writes its result and enqueues the next job. Failures are
   stored on the job and, for decisive errors, on the project.
5. Clips arrive in `ready_for_review`. A user approves or rejects them.
6. A material edit (timing, aspect, caption style, crop) clears the approval and
   re-renders. The clip returns to review.

### No speech provider? Add a real transcript

When transcription is not configured the project stops with
`provider_not_configured`. `POST /projects/{id}/transcript` accepts real
transcript lines with timings and starts the analysis step. This is user data,
not generated text. The web app shows the form on the project page.

## Publishing safety rules

- Only a clip with `approved_at`, an approved version equal to the current
  version, and a rendered file can be published.
- Every destination gets its own `social_posts` row with a unique
  idempotency key.
- Each post stores a `publish_confirmations` row: actor, time, content version,
  post text and destination account.
- Two publish modes exist: `direct` and `upload_draft` (upload as private, then
  finish in the platform's own app). The mode is stored and shown. A platform
  offers only the modes its capability list contains.
- A retry is refused when the platform may already hold the post. Reconcile
  first. Retry is allowed only after an explicit platform rejection.
- A draft or upload hand-off is never shown as published. States are separate.

## Analytics honesty rules

- Metrics are nullable. A null value means the platform did not return it.
- Every snapshot keeps a capture time. History is added, never overwritten.
- The overview lists which metrics were actually available, and why others
  are missing.
- Account growth is shown as a trend, never as proof that a clip caused it.

## Operations

Monitoring:

- `GET /health` is a liveness check. `GET /health/ready` also queries the database.
- `GET /workspaces/{id}/system/status` shows queue depth, worker heartbeat,
  publishing failures and stale analytics syncs.
- The worker writes a heartbeat row on every loop. A worker older than
  `WORKER_STALE_AFTER_SECONDS` is reported as stale.

Retention:

```bash
cd backend
python -m scripts.retention            # report only
python -m scripts.retention --apply    # delete what the policy allows
```

Backup and restore (SQLite and local storage):

```bash
cd backend
python -m scripts.backup create --out backups
python -m scripts.backup verify backups/klippd-backup-YYYYmmdd-HHMMSS.zip
python -m scripts.backup restore backups/klippd-backup-YYYYmmdd-HHMMSS.zip --yes
```

The restore keeps a copy of the current database as `klippd.db.before-restore`.
For PostgreSQL use `pg_dump` and `pg_restore`.

## PostgreSQL and MinIO locally

```bash
docker compose up -d
```

This starts PostgreSQL on `127.0.0.1:5432` and MinIO on `127.0.0.1:9000`
(console on `:9001`, login `minioadmin` / `minioadmin`). The bucket `klippd` is
created for you.

Use PostgreSQL:

```bash
KLIPPD_DATABASE_URL=postgresql+psycopg://klippd:klippd@127.0.0.1:5432/klippd
```

Use MinIO as storage:

```bash
KLIPPD_STORAGE_PROVIDER=minio
KLIPPD_STORAGE_BUCKET=klippd
KLIPPD_STORAGE_ENDPOINT=http://127.0.0.1:9000
KLIPPD_STORAGE_REGION=us-east-1
KLIPPD_STORAGE_ACCESS_KEY=minioadmin
KLIPPD_STORAGE_SECRET_KEY=minioadmin
```

Run the suite against PostgreSQL in Docker:

```bash
bash backend/scripts/test_postgres.sh
```

## Design system

The web app uses one token file, `web/tokens.css`, with light and dark values,
and `web/styles.css` for the components. The palette is warm white, ink, greys
and nude brown; the accent replaces the old lime green. Body text uses the
system UI font, so Apple devices get SF Pro without shipping the font file.
Headings use the system serif (New York on Apple devices).

Glass is used only on the sidebar, modals, popovers, toasts and floating video
controls. Tables, transcripts and forms stay solid. Every status has a word,
not only a colour. The Theme button switches light and dark; the system
preference is the default.

## Tests

```bash
cd backend
python -m pytest
```

72 tests, including a 25-check end-to-end script, admin access control,
publishing outcome safety, resumable uploads, imports, campaigns, earnings
and quality.

The pipeline tests use a real 12 second video generated by FFmpeg and a real
render, so they need FFmpeg installed. Social and transcription providers are
fakes in tests only.

## Security notes

- Passwords use scrypt with a per-user salt.
- Session tokens are HMAC-SHA256 signed and expire.
- Provider tokens are encrypted at rest with an authenticated HMAC keystream
  cipher (stdlib only, see `app/security.py`). Replace `TokenCipher` with a KMS
  or AES-GCM adapter in production if you prefer a standard AEAD.
- Every resource lookup checks workspace membership. A missing workspace
  returns 404, not 403, so identifiers cannot be probed.
- Upload links, download links and OAuth state values are signed and expire.
- Rate limits apply to sign in, sign up, uploads, publishing and other API
  calls. The limiter is in process; use a shared limiter or gateway when you
  run more than one API process.
- Security headers are set on every response.
- Account deletion needs the password. Data export never includes provider
  secrets.
- No connection or publish state is simulated. Missing credentials produce a
  `provider_not_configured` error with setup instructions.

## Known limitations

- TikTok publishing requires an approved developer app and the `video.publish`
  scope. Until then the API reports a setup state.
- TikTok status uses the documented `publish_id` flow. Re-verify field names
  against the current official docs before production.
- The YouTube adapter is written to the official API shape but has not been
  run against a live channel. Verify the upload and metrics fields before you
  enable it.
- The S3 storage adapter signs requests with SigV4 but has not been run against
  a live bucket. Test it with your provider first.
- Highlight detection is a heuristic. It is a ranking aid, not a virality
  prediction. An LLM adapter can replace it behind the same interface.
- Caption burning depends on the FFmpeg build. If the subtitles filter is not
  available the clip renders without captions, and the version records
  `captions_burned: false`.
- Retention and backups are commands. No scheduler runs them.
- Team roles exist in the data model, but member management endpoints stop at
  listing members. No invite flow yet.

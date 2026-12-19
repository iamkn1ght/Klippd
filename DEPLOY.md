# Deploy Klippd (free-tier private beta)

This runbook sets up the no-card private beta:

| Part | Service | Notes |
| --- | --- | --- |
| Web app (static `web/`) | Vercel Hobby | No build step. Browser calls the Render API directly. |
| API | Render free web service | `render.yaml` at the repo root. Binds to `$PORT`. |
| Database | Neon free Postgres | Suspend and wake are handled by the API. |
| Files | Neon object storage or Supabase Storage | S3-compatible bucket through the S3 adapter. |
| Worker (FFmpeg, captions, transcription) | Your laptop with Docker | Same Neon database and bucket as the API. |
| Transcription | Groq | `whisper-large-v3-turbo` with segment timestamps. |

Do the steps in this order: **1 Neon and bucket, 2 Render service, 3 Vercel
project, 4 set `KLIPPD_CORS_ORIGINS` and redeploy Render, 5 laptop worker**.
Never commit `.env` files or print secret values.

Live private beta (2026-12-19): web `https://klippd-web.vercel.app`, API
`https://klippd.onrender.com`. `web/config.js` points to that API. On Render,
`KLIPPD_CORS_ORIGINS` includes `https://klippd-web.vercel.app`.

The free storage allowance is 1 GB. The API warns the staff Admin page at 80%
and blocks new uploads with a plain message at the cap. Set
`KLIPPD_STORAGE_QUOTA_MB=1024` (the default) to match your plan.

---

## 1. Neon database and object storage

1. Create a Neon project and a database named `klippd`. In **Connect**, copy:
   - the **pooled** connection string (host ends in `-pooler`) for Render;
   - the **direct** connection string for the laptop worker and migrations.
   - The app accepts plain `postgresql://` URLs and switches to the installed
     psycopg driver. If the URL contains `channel_binding`, the app removes it
     and logs a clear warning at startup.
2. Create one private bucket with your storage provider:
   - **Neon object storage**: create a bucket and an access key in the Neon
     dashboard. Copy the S3 endpoint, region, bucket name, access key and secret.
   - **Supabase Storage**: create a bucket, then open **Project Settings →
     Storage → S3 Connection**. The endpoint is
     `https://<project-ref>.storage.supabase.co/storage/v1/s3`; copy the region,
     access key and secret.
3. Keep `KLIPPD_STORAGE_QUOTA_MB=1024` (or your plan's limit). The Admin page
   shows storage use and a warning from 80%.

S3 adapter test variables (not app runtime settings; used only by
`backend/tests/test_storage_s3.py`):

| Variable | Where the value comes from |
| --- | --- |
| `KLIPPD_TEST_S3_ENDPOINT` | Provider S3 endpoint URL (Supabase or Neon dashboard) |
| `KLIPPD_TEST_S3_BUCKET` | Bucket name you created |
| `KLIPPD_TEST_S3_REGION` | Optional; provider region, default `us-east-1` |
| `KLIPPD_TEST_S3_ACCESS_KEY` | Provider S3 access key |
| `KLIPPD_TEST_S3_SECRET_KEY` | Provider S3 secret key |

Run from `backend/`: `python -m pytest tests/test_storage_s3.py`. Without these
four required values the five S3 tests are skipped. If they are not in your
environment, the live provider test has not run.

## 2. Render service (API)

1. In Render: **New → Blueprint**, pick the GitHub repo
   `https://github.com/iamkn1ght/Klippd`. Render reads `render.yaml`:
   - type `web`, plan `free`, root directory `backend`
   - build: `pip install --no-cache-dir -r requirements.txt`
   - start: `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT`
   - health check: `/health/ready`
2. Fill every `sync: false` value in the Blueprint form:

| Render environment variable | Where the value comes from |
| --- | --- |
| `KLIPPD_APP_ENV` | Fixed `production` in `render.yaml` |
| `KLIPPD_SECRET_KEY` | Generate once: `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Use the same value on the worker. |
| `KLIPPD_DATABASE_URL` | Neon **pooled** connection string |
| `KLIPPD_STORAGE_PROVIDER` | Fixed `s3` |
| `KLIPPD_STORAGE_BUCKET` | Bucket name from step 1 |
| `KLIPPD_STORAGE_REGION` | Storage provider region |
| `KLIPPD_STORAGE_ENDPOINT` | S3 endpoint URL from step 1. Leave empty only for AWS S3. |
| `KLIPPD_STORAGE_ACCESS_KEY` | Storage provider access key |
| `KLIPPD_STORAGE_SECRET_KEY` | Storage provider secret key |
| `KLIPPD_API_BASE_URL` | Render service URL, for example `https://klippd.onrender.com` (no trailing slash) |
| `KLIPPD_APP_BASE_URL` | Same Render service URL |
| `KLIPPD_CORS_ORIGINS` | Leave empty for now. Step 4 sets the Vercel domain, for example `https://klippd-web.vercel.app`. |
| `KLIPPD_TRANSCRIPTION_PROVIDER` | Fixed `groq`. `openai` also works with the same Whisper-compatible adapter. |
| `KLIPPD_TRANSCRIPTION_BASE_URL` | Fixed `https://api.groq.com/openai/v1` |
| `KLIPPD_TRANSCRIPTION_MODEL` | Fixed `whisper-large-v3-turbo` |
| `KLIPPD_TRANSCRIPTION_API_KEY` | Groq API key from `console.groq.com` → API Keys |
| `KLIPPD_ERROR_WEBHOOK_URL` | Optional Slack or Discord webhook URL; leave empty to log only |

Fixed values in `render.yaml`: `KLIPPD_DATA_DIR=/tmp/klippd`,
`KLIPPD_STORAGE_CACHE_MB=256`, `KLIPPD_STORAGE_QUOTA_MB=1024`,
`KLIPPD_MAX_UPLOAD_MB=1024`, `KLIPPD_RATE_LIMIT_ENABLED=true`,
`KLIPPD_LOG_JSON=true`, `KLIPPD_AUTO_DELETE_SOURCE_AFTER_EXPORT=true`,
`KLIPPD_TRUSTED_PROXIES=10.0.0.0/8` (Render's proxy comes from Render's private
network, so `X-Forwarded-For` is trusted only from that peer range), and
`KLIPPD_TRANSCRIPTION_BASE_URL` / `MODEL` above.

3. Deploy. Check `https://<render-service>.onrender.com/health/ready` returns
   `200` with `"database":"ok"`. The first request after idle can take up to a
   minute while Render starts the service and Neon wakes.
4. `APP_ENV=production` refuses to start with SQLite, local storage, a weak
   secret key, rate limits off or missing S3 bucket/keys. Read the Render log
   for the exact missing variable name.

## 3. Vercel project (web app)

1. In Vercel: **Add New → Project**, import the same GitHub repo.
   - **Framework Preset**: Other. **Root Directory**: leave the repo root, or
     set it to `web`. Both work: the repo root reads `vercel.json` (with
     `outputDirectory: "web"`); a root of `web` reads `web/vercel.json`. Both
     files carry the same security headers, CSP, cache rules and `/terms`,
     `/privacy`, `/takedown` rewrites.
   - **Build Command**: leave empty (or turn Override on and leave it empty).
     There is no build step.
   - Deploy.
2. Set the API base URL in `web/config.js` before deploying:

   ```js
   window.KLIPPD_CONFIG = {
     apiBaseUrl: "https://klippd.onrender.com",
   };
   ```

   Use your Render service URL, with no trailing slash. Commit and push, or edit
   it on Vercel if your project uses the same repo. For local FastAPI work,
   change it back to `""`. The app calls the Render
   API directly for JSON, chunked uploads, status and downloads. No Vercel
   rewrite proxies `/api` or uploads.
3. `vercel.json` also sends security headers, cache rules, and rewrites
   `/terms`, `/privacy` and `/takedown` to `web/legal/*.html`. Its
   `Content-Security-Policy` allows `connect-src https://*.onrender.com`. If you
   use a custom API domain, add that origin to `connect-src` in `vercel.json`
   and redeploy Vercel.
4. **Vercel environment variables**: none. This is a static site with no build
   step; the only web setting is `apiBaseUrl` in `web/config.js`.

## 4. Set CORS and redeploy Render

1. In Vercel, copy the production URL, for example
   `https://klippd-web.vercel.app`.
2. In Render → your service → **Environment**, set:

   | Variable | Value |
   | --- | --- |
   | `KLIPPD_CORS_ORIGINS` | `https://klippd-web.vercel.app` (comma-separated if you also need preview domains; no spaces are required) |

3. Save. Render redeploys automatically. If it does not, use **Manual Deploy →
   Deploy latest commit**. Wait for `/health/ready` to return `200`.
4. CORS allows the `Authorization`, `Content-Type` and `X-Request-ID` headers
   and `GET`, `POST`, `PUT`, `PATCH`, `DELETE`, `OPTIONS` methods. Sessions use
   the `Authorization: Bearer <token>` header stored in `localStorage`; no
   cookie is used. Uploads and downloads work cross-origin.

## 5. Worker on your laptop with Docker

Build the image once from the repo root. It includes FFmpeg and DejaVu fonts.

```bash
docker build -t klippd-worker .
```

Create a local `.env.worker` file (keep it out of git) with these values:

| Worker environment variable | Where the value comes from |
| --- | --- |
| `KLIPPD_APP_ENV` | `production` |
| `KLIPPD_SECRET_KEY` | Same value as Render |
| `KLIPPD_DATABASE_URL` | Neon **direct** connection string (host without `-pooler`) |
| `KLIPPD_STORAGE_PROVIDER` | `s3` |
| `KLIPPD_STORAGE_BUCKET` | Same bucket as Render |
| `KLIPPD_STORAGE_REGION` | Same region as Render |
| `KLIPPD_STORAGE_ENDPOINT` | Same endpoint as Render |
| `KLIPPD_STORAGE_ACCESS_KEY` | Same access key as Render |
| `KLIPPD_STORAGE_SECRET_KEY` | Same secret key as Render |
| `KLIPPD_DATA_DIR` | `/app/backend/data` |
| `KLIPPD_WORKER_NAME` | `worker-laptop` |
| `KLIPPD_STORAGE_CACHE_MB` | Local cache limit, for example `2048` |
| `KLIPPD_TRANSCRIPTION_PROVIDER` | `groq` |
| `KLIPPD_TRANSCRIPTION_BASE_URL` | `https://api.groq.com/openai/v1` |
| `KLIPPD_TRANSCRIPTION_MODEL` | `whisper-large-v3-turbo` |
| `KLIPPD_TRANSCRIPTION_API_KEY` | Groq API key from `console.groq.com` |
| `KLIPPD_AUTO_DELETE_SOURCE_AFTER_EXPORT` | `true` (deletes source, proxy and audio after an editor downloads the export pack; rendered clips stay) |
| `KLIPPD_RETENTION_DAYS` | `0` |
| `KLIPPD_ERROR_WEBHOOK_URL` | Optional, same as Render |

Start the worker (it talks directly to Neon and the bucket):

```bash
docker run -d --name klippd-worker --restart unless-stopped \
  --env-file .env.worker \
  -v klippd-worker-data:/app/backend/data \
  klippd-worker python -m app.worker
docker logs -f klippd-worker
```

The worker needs the same FFmpeg image as the Dockerfile. To run migrations by
hand (Render also runs `alembic upgrade head` on start):

```bash
docker run --rm --env-file .env.worker klippd-worker alembic upgrade head
```

## 6. First check and daily use

1. Open the Vercel URL in a browser in private mode.
2. Sign up and create a project. Upload a file. The browser sends chunks
   directly to `https://<render-service>.onrender.com/api/v1/uploads/...`
   (never through Vercel). The laptop worker claims the job, renders clips, and
   uploads them to the bucket.
3. Open Admin as a staff user (`python -m scripts.make_staff` inside the worker
   container, or use the Admin page) and check workers, queue and storage use.
4. If the API was idle, the page shows “Server is waking up…” after a few
   seconds and continues when the API answers.

Backups: Neon keeps the database; use a Neon branch or PITR in the Neon
dashboard, or `pg_dump "$KLIPPD_DATABASE_URL"` with local Postgres tools.
Enable bucket versioning in your storage provider if it supports it.

Rollback: in Vercel use **Deployments → Rollback**; in Render use **Deploys →
Rollback** to the previous deploy. For a bad database migration, restore a Neon
branch or dump taken before the deploy.

---

## Appendix: alternative single EC2 server with S3

The original one-server setup still works with `Dockerfile`,
`docker-compose.prod.yml`, `Caddyfile` and `.env.production.example`. It needs
a domain, Docker Engine and an AWS S3 bucket; it does not need Vercel or
Render.

1. Create an EC2 server (Ubuntu 24.04 LTS, 2 vCPU, 4 GB RAM or more, 30 GB
   disk or more) and open ports 22, 80 and 443. Create a domain A record for
   its IP. Create an S3 bucket with Block Public Access on and an IAM user with
   `s3:GetObject`, `s3:PutObject` and `s3:DeleteObject` on `BUCKET/*`.
2. Install Docker Engine and the Compose plugin on the server, then:
   ```bash
   sudo mkdir -p /opt/klippd && sudo chown "$USER":"$USER" /opt/klippd
   git clone https://github.com/iamkn1ght/Klippd.git /opt/klippd
   cd /opt/klippd
   cp .env.production.example .env && chmod 600 .env
   ```
   Fill `.env`: `DOMAIN`, `POSTGRES_PASSWORD`, `KLIPPD_SECRET_KEY`, S3 values,
   `KLIPPD_TRANSCRIPTION_API_KEY`, `KLIPPD_ERROR_WEBHOOK_URL`, and the public
   URLs. For Groq set `KLIPPD_TRANSCRIPTION_BASE_URL=https://api.groq.com/openai/v1`
   and `KLIPPD_TRANSCRIPTION_MODEL=whisper-large-v3-turbo` (or keep OpenAI
   `whisper-1`). `KLIPPD_APP_ENV=production` refuses SQLite, local storage, the
   fake provider, a weak secret key and disabled rate limits.
   `KLIPPD_TRUSTED_PROXIES=172.30.0.2/32` trusts `X-Forwarded-For` only from
   Caddy. `KLIPPD_CORS_ORIGINS` must match the HTTPS domain.
3. Start the stack:
   ```bash
   docker compose -f docker-compose.prod.yml build
   docker compose -f docker-compose.prod.yml up -d
   docker compose -f docker-compose.prod.yml ps
   curl -fsS "https://YOUR_DOMAIN/health/ready"
   ```
   The `migrate` service runs `alembic upgrade head` before `api` and `worker`
   start. Create staff with
   `docker compose -f docker-compose.prod.yml exec api python -m scripts.make_staff you@example.com`.
4. Backups and restore:
   ```bash
   bash backend/scripts/backup_postgres.sh backups
   # daily cron example:
   # 15 3 * * * cd /opt/klippd && bash backend/scripts/backup_postgres.sh backups >> /var/log/klippd-backup.log 2>&1
   bash backend/scripts/restore_postgres.sh backups/klippd-db-YYYYMMDD-HHMMSS.sql.gz --yes
   ```
   Restore replaces database objects. Stop traffic first if you can.
5. Upgrade and rollback:
   ```bash
   cd /opt/klippd
   docker tag klippd:latest klippd:rollback
   bash backend/scripts/backup_postgres.sh backups
   git pull --ff-only
   docker compose -f docker-compose.prod.yml build
   docker compose -f docker-compose.prod.yml up -d
   curl -fsS "https://YOUR_DOMAIN/health/ready"
   ```
   If the new version is bad: `docker compose -f docker-compose.prod.yml down`;
   `docker tag klippd:rollback klippd:latest`; if a migration changed, start
   `postgres`, restore the pre-upgrade dump with `--yes`, then
   `docker compose -f docker-compose.prod.yml up -d --no-build`.

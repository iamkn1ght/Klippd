# Deploy Klippd (private beta, one EC2 server with S3)

This runbook sets up Klippd on one Ubuntu server with Docker Compose, Caddy
(HTTPS), PostgreSQL in a container, and an AWS S3 bucket for media. The API and
worker use the same Docker image. The image includes FFmpeg and DejaVu fonts for
captions.

## 1. What you need

- One EC2 server (Ubuntu 24.04 LTS, 2 vCPU and 4 GB RAM or more, 30 GB disk or
  more). Open ports 22, 80 and 443 in the security group.
- A domain name (or subdomain) with an A record that points to the server IP.
  Caddy gets and renews the HTTPS certificate for this name.
- An S3 bucket in one region. Keep Block Public Access on. Turn on bucket
  versioning so a deleted object can be recovered.
- An IAM user with programmatic access and this policy on the bucket
  (`BUCKET` is the bucket name):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
      "Resource": "arn:aws:s3:::BUCKET/*"
    }
  ]
}
```

- An OpenAI API key for transcription (`whisper-1`).
- Optional: a Slack or Discord incoming webhook URL for error alerts.

## 2. Server setup

Log in with SSH and install Docker Engine and the Compose plugin:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
# Log out and back in so the docker group applies.
docker --version
docker compose version
```

Put the code in `/opt/klippd`:

```bash
sudo mkdir -p /opt/klippd
sudo chown "$USER":"$USER" /opt/klippd
git clone https://github.com/iamkn1ght/Klippd.git /opt/klippd
cd /opt/klippd
```

Create the environment file and fill every placeholder:

```bash
cp .env.production.example .env
chmod 600 .env
# Edit .env: DOMAIN, POSTGRES_PASSWORD, KLIPPD_SECRET_KEY, S3 values,
# KLIPPD_TRANSCRIPTION_API_KEY, KLIPPD_ERROR_WEBHOOK_URL, and public URLs.
python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # for KLIPPD_SECRET_KEY
```

Notes on settings:

- `KLIPPD_APP_ENV=production` makes the app refuse SQLite, local storage, the
  fake provider, a weak secret key and disabled rate limits.
- `KLIPPD_STORAGE_PROVIDER=s3` stores all media in the bucket. Leave
  `KLIPPD_STORAGE_ENDPOINT` empty for AWS S3.
- `KLIPPD_TRUSTED_PROXIES=172.30.0.2/32` is the fixed address of Caddy in the
  `proxy` network. Only Caddy can set `X-Forwarded-For`, so rate limits see the
  real client IP and other peers cannot spoof it.
- `KLIPPD_CORS_ORIGINS` and the two base URLs must match the HTTPS domain.

## 3. First start

```bash
cd /opt/klippd
docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml up -d
docker compose -f docker-compose.prod.yml ps
```

The `migrate` service runs `alembic upgrade head` before `api` and `worker`
start. Check the stack:

```bash
curl -fsS "https://YOUR_DOMAIN/health"
curl -fsS "https://YOUR_DOMAIN/health/ready"
docker compose -f docker-compose.prod.yml logs -f api worker
```

Open `https://YOUR_DOMAIN` in a browser and create the first account. To make
a user staff (Admin page):

```bash
docker compose -f docker-compose.prod.yml exec api python -m scripts.make_staff you@example.com
```

To create a user without the browser:

```bash
docker compose -f docker-compose.prod.yml exec api \
  python -m scripts.create_user you@example.com 'a-long-password' 'Workspace name'
```

The API runs as one process. The rate limiter keeps its counters in memory, so
do not add more API replicas without a shared limiter.

## 4. Backups (pg_dump)

Media lives in S3. The database is the only state on the server besides the
Caddy certificates. Run a backup before every upgrade and daily with cron:

```bash
cd /opt/klippd
bash backend/scripts/backup_postgres.sh backups
```

The script uses `docker compose ... exec postgres pg_dump` and writes
`backups/klippd-db-YYYYMMDD-HHMMSS.sql.gz`. Copy backups off the server (for
example with `aws s3 cp`) and keep a few days in another place.

Daily cron example (`crontab -e`):

```cron
15 3 * * * cd /opt/klippd && bash backend/scripts/backup_postgres.sh backups >> /var/log/klippd-backup.log 2>&1
```

Check a dump file with `gzip -t backups/FILE.sql.gz`.

## 5. Restore

Restore replaces database objects. Stop traffic first if you can.

```bash
cd /opt/klippd
bash backend/scripts/restore_postgres.sh backups/klippd-db-YYYYMMDD-HHMMSS.sql.gz --yes
```

When using Docker Compose, the script stops `api` and `worker`, loads the dump
through the `postgres` service, then starts `api` and `worker` again. The
schema must match the code version you run after the restore. If you restore a
dump from an older release, deploy the matching code (see rollback).

## 6. Upgrade and rollback

### Upgrade

```bash
cd /opt/klippd
docker tag klippd:latest klippd:rollback        # keep the last good image
bash backend/scripts/backup_postgres.sh backups
git pull --ff-only
docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml up -d
curl -fsS "https://YOUR_DOMAIN/health/ready"
```

The `migrate` service applies new migrations once before API and worker start.

### Rollback

If the new version is bad:

1. Stop the stack:
   ```bash
   cd /opt/klippd
   docker compose -f docker-compose.prod.yml down
   ```
2. Put the previous image back under the `latest` tag:
   ```bash
   docker tag klippd:rollback klippd:latest
   ```
3. If the upgrade added a migration, restore the database dump taken just
   before the upgrade (the old code does not know the new schema):
   ```bash
   docker compose -f docker-compose.prod.yml up -d postgres
   # wait until postgres is healthy, then restore:
   bash backend/scripts/restore_postgres.sh backups/klippd-db-YYYYMMDD-HHMMSS.sql.gz --yes
   ```
   If no migration changed, skip the restore.
4. Start the old version without building:
   ```bash
   docker compose -f docker-compose.prod.yml up -d --no-build
   curl -fsS "https://YOUR_DOMAIN/health/ready"
   ```

Migrations can also be reversed by hand with
`docker compose -f docker-compose.prod.yml run --rm --no-deps api alembic downgrade -1`
before starting the old image, but a downgrade can drop columns or data. Restore
from the pre-upgrade dump is the safe path.

## 7. Operations

- Logs: `docker compose -f docker-compose.prod.yml logs -f api worker caddy`.
  Set `KLIPPD_LOG_JSON=true` to send JSON log lines to a collector.
- Error tracking: set `KLIPPD_ERROR_WEBHOOK_URL` to a Slack or Discord incoming
  webhook (or any URL that accepts JSON). Slack gets `{"text": ...}`, Discord
  gets `{"content": ...}`. A failed webhook never breaks a request.
- Health: Caddy only proxies to `api:8000`; PostgreSQL and the worker are not
  published to the internet. The proxy network subnet is `172.30.0.0/24`.
- Disk: the S3 download cache is under `/app/backend/data/work` in each
  container and is trimmed to `KLIPPD_STORAGE_CACHE_MB`. Rebuild images and run
  `docker system prune` when disk gets full.
- HTTPS: Caddy keeps certificates in the `caddy_data` volume. Back it up with
  the server if you want to avoid new certificate requests.
- Media backup: turn on S3 bucket versioning. Klippd never deletes objects
  outside the bucket prefix it owns.
- Retention: `KLIPPD_RETENTION_DAYS` is 0, so automatic source deletion is off.
  Run `python -m scripts.retention` by hand when you need it.

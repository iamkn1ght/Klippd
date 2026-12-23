# Klippd

Klippd cuts a long video into short vertical clips with captions, checks each clip against the campaign rules before export, and keeps the log of posted clips and earnings estimates.

## Run locally

You need Python 3.12 or newer and FFmpeg with ffprobe on the PATH.

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r backend/requirements.txt   # Windows
# source .venv/bin/activate && pip install -r backend/requirements.txt   # macOS or Linux

cd backend
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"   # put this in KLIPPD_SECRET_KEY
python -m alembic upgrade head
```

Start the API and web app:

```bash
cd backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Start the worker in a second terminal:

```bash
cd backend
python -m app.worker
```

Open `http://127.0.0.1:8000` and create an account. The web app is plain HTML, CSS and JavaScript in `web/`, served by the API.

## Run the tests

```bash
cd backend
python -m pytest
```

The pipeline tests generate a short video with FFmpeg, so FFmpeg must be installed.

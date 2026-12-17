# Klippd API and worker image. FFmpeg and DejaVu fonts are needed for clips and captions.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ffmpeg \
        fontconfig \
        fonts-dejavu-core \
        ca-certificates \
        curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

COPY backend /app/backend
COPY web /app/web

RUN useradd --create-home --uid 10001 klippd \
    && mkdir -p /app/backend/data \
    && chown -R klippd:klippd /app
USER klippd

WORKDIR /app/backend
EXPOSE 8000

# Migrations run in the compose "migrate" service before API and worker start.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

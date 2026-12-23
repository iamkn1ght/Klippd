"""FastAPI application factory."""

from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, text

from . import __version__
from .api import (
    account,
    admin,
    analytics,
    auth,
    campaigns,
    contact,
    clips,
    earnings,
    imports,
    media_files,
    projects,
    publishing,
    quality,
    reviews,
    social,
    system,
    usage,
)
from .config import get_settings
from .db import SessionLocal, init_db, wait_for_database
from .errors import register_error_handlers
from .logging_setup import configure_logging, request_id_var
from .models import SocialPlatform
from .ratelimit import rate_limit_middleware

logger = logging.getLogger("klippd.api")

API_PREFIX = "/api/v1"


def seed_social_platforms() -> None:
    from .providers.social.registry import provider_statuses

    db = SessionLocal()
    try:
        for item in provider_statuses():
            row = db.scalar(select(SocialPlatform).where(SocialPlatform.key == item["key"]))
            if row is None:
                db.add(
                    SocialPlatform(
                        key=item["key"],
                        display_name=item["display_name"],
                        enabled=item["configured"],
                    )
                )
            else:
                row.display_name = item["display_name"]
                row.enabled = item["configured"]
        db.commit()
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):  # pragma: no cover - startup wiring
    settings = get_settings()
    configure_logging(settings)
    settings.validate_runtime()
    settings.ensure_dirs()
    wait_for_database()
    init_db()
    seed_social_platforms()
    logger.info("Klippd API started (env=%s)", settings.app_env)
    yield


async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    return response


def create_app() -> FastAPI:
    settings = get_settings()
    docs_enabled = settings.docs_enabled
    app = FastAPI(
        title="Klippd API",
        version=__version__,
        description=(
            "AI video clipping, publishing and analytics. "
            "Approval always comes before publishing, and metrics are only "
            "shown when a platform returns them."
        ),
        docs_url="/api/docs" if docs_enabled else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if docs_enabled else None,
        lifespan=lifespan,
    )

    if settings.cors_origin_list:
        # Sessions use the Authorization: Bearer header (no cookies), so the
        # web app on Vercel can call this API directly with credentials off.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
            expose_headers=[
                "Content-Disposition",
                "Retry-After",
                "X-RateLimit-Limit",
                "X-RateLimit-Window",
                "X-Request-ID",
            ],
            max_age=600,
        )

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        token = request_id_var.set(request_id)
        try:
            response = await call_next(request)
            response.headers.setdefault("X-Request-ID", request_id)
            return response
        finally:
            request_id_var.reset(token)

    app.middleware("http")(security_headers_middleware)
    app.middleware("http")(rate_limit_middleware)

    register_error_handlers(app)

    for module in (
        auth,
        projects,
        media_files,
        clips,
        social,
        publishing,
        analytics,
        account,
        system,
        admin,
        campaigns,
        contact,
        imports,
        earnings,
        quality,
        usage,
        reviews,
    ):
        app.include_router(module.router, prefix=API_PREFIX)

    @app.get("/health", tags=["system"])
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    @app.get("/health/ready", tags=["system"])
    def ready() -> JSONResponse:
        """Readiness: the process is up and the database answers a query."""
        db = SessionLocal()
        try:
            db.execute(text("SELECT 1"))
            database = "ok"
        except Exception as exc:  # pragma: no cover - only on a broken database
            database = f"error: {exc}"
        finally:
            db.close()
        status = "ok" if database == "ok" else "unavailable"
        return JSONResponse(
            status_code=200 if status == "ok" else 503,
            content={"status": status, "database": database, "version": __version__},
        )

    @app.get("/api/v1/system/info", tags=["system"])
    def system_info() -> dict:
        from .providers.social import provider_statuses
        from .providers.transcription import get_transcription_provider

        provider = get_transcription_provider(settings)
        return {
            "env": settings.app_env,
            "storage_provider": settings.storage_provider,
            "transcription_provider": getattr(provider, "name", "unknown"),
            "rate_limit_enabled": settings.rate_limit_enabled,
            "google_client_id": settings.google_client_id or None,
            "google_api_key": settings.google_api_key or None,
            "youtube_api_key_configured": bool(settings.youtube_api_key),
            "platforms": [
                {"key": item["key"], "configured": item["configured"]} for item in provider_statuses()
            ],
        }

    web_dir: Path = settings.web_path
    legal_dir = web_dir / "legal"
    for legal_name in ("terms", "privacy", "takedown", "contact"):
        legal_file = legal_dir / f"{legal_name}.html"
        if legal_file.is_file():
            def _legal_page(path: Path = legal_file) -> FileResponse:
                return FileResponse(path, media_type="text/html")

            app.add_api_route(f"/{legal_name}", _legal_page, methods=["GET"], include_in_schema=False)
    if web_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(web_dir), html=True), name="web")

    return app


app = create_app()

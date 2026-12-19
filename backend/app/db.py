"""Database engine, session factory and UTC helpers."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings

logger = logging.getLogger("klippd.db")


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_utc(value: datetime | None) -> datetime | None:
    """Return an aware UTC datetime.

    SQLite drops the timezone, so naive values are treated as UTC.
    """
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def iso(value: datetime | None) -> str | None:
    converted = to_utc(value)
    return converted.isoformat() if converted else None


def normalize_database_url(raw_url: str) -> tuple[str, bool]:
    """Use the psycopg driver and drop channel_binding from a Postgres URL.

    Neon connection strings can include ``channel_binding=require``. The
    channel binding setting is not needed by psycopg here, so it is removed
    and the caller logs a clear message. Plain ``postgresql://`` URLs are
    switched to the installed psycopg driver.
    """
    parsed = make_url(raw_url)
    query = dict(parsed.query)
    removed = False
    for key in list(query):
        if key.lower() == "channel_binding":
            query.pop(key)
            removed = True
    changed = False
    if parsed.drivername in {"postgres", "postgresql"}:
        parsed = parsed.set(drivername="postgresql+psycopg")
        changed = True
    if removed or changed:
        parsed = parsed.set(query=query)
    return parsed.render_as_string(hide_password=False), removed


def _make_engine():
    settings = get_settings()
    url, removed_channel_binding = normalize_database_url(settings.database_url)
    if removed_channel_binding:
        logger.warning(
            "KLIPPD_DATABASE_URL contained channel_binding. It was removed so the app can connect."
        )
    connect_args = {}
    if url.startswith("sqlite"):
        connect_args = {"check_same_thread": False}
        settings.ensure_dirs()
        engine = create_engine(url, connect_args=connect_args, future=True, pool_pre_ping=True)

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_connection, _record):  # pragma: no cover - driver hook
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

        return engine

    return create_engine(
        url,
        future=True,
        pool_pre_ping=True,
        pool_size=max(1, int(settings.database_pool_size)),
        max_overflow=max(0, int(settings.database_max_overflow)),
        pool_recycle=max(0, int(settings.database_pool_recycle_seconds)),
        pool_timeout=30,
    )


engine = _make_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def wait_for_database(
    target_engine=None,
    *,
    attempts: int | None = None,
    delay: float | None = None,
    sleep=time.sleep,
) -> None:
    """Wait through a short database wake-up on the first connection.

    Neon suspends idle computes. The first query can fail or time out while the
    compute starts again. A few short retries make a cold request succeed.
    """
    settings = get_settings()
    engine_to_use = target_engine or engine
    tries = max(1, int(attempts if attempts is not None else settings.database_connect_retries))
    pause = (
        float(delay)
        if delay is not None
        else float(settings.database_connect_retry_delay_seconds)
    )
    last_error: Exception | None = None
    for attempt in range(1, tries + 1):
        try:
            with engine_to_use.connect() as connection:
                connection.execute(text("SELECT 1"))
            return
        except SQLAlchemyError as exc:
            last_error = exc
            if attempt >= tries:
                break
            logger.warning(
                "Database wake-up check failed (%s/%s); retrying in %.1f s.",
                attempt,
                tries,
                pause,
            )
            sleep(pause)
    raise RuntimeError(
        "The database is not reachable. Check KLIPPD_DATABASE_URL and that the database is awake. "
        + str(last_error)
    ) from last_error


def init_db() -> None:
    """Create tables from metadata.

    Alembic owns production schema changes. This helper keeps tests and the
    first local run simple.
    """
    from . import models  # noqa: F401  (register mappers)

    Base.metadata.create_all(bind=engine)

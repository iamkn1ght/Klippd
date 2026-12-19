"""Background worker.

Run with ``python -m app.worker``. Use ``--once`` to process a single job and
exit (tests and CI use this). Jobs are durable database rows, so a restart
never loses queued work.
"""

from __future__ import annotations

import argparse
import logging
import signal
import time

from sqlalchemy.orm import Session

from .config import get_settings
from .db import SessionLocal, init_db, wait_for_database
from .logging_setup import configure_logging
from .errors import JobFailure
from .jobs import claim_job, mark_failed, mark_succeeded, reap_timed_out_jobs, recover_stuck_projects
from .media import MediaError
from .monitoring import record_heartbeat
from .providers.social.base import ProviderError
from .providers.transcription import TranscriptionError
from .services import analytics, pipeline, publishing
from .storage import StorageError

logger = logging.getLogger("klippd.worker")

HANDLERS = {
    **pipeline.HANDLERS,
    "publish_post": publishing.handle_publish_post,
    "sync_metrics": analytics.handle_sync_metrics,
}

_stop = False


def _handle_signal(signum, frame):  # pragma: no cover - process signal
    global _stop
    _stop = True
    logger.info("Worker received signal %s; finishing the current job.", signum)


def execute_job(db: Session, job) -> str:
    handler = HANDLERS.get(job.job_type)
    if handler is None:
        return mark_failed(db, job, code="unknown_job_type", message=f"No handler for '{job.job_type}'.")

    try:
        output = handler(db, job)
    except JobFailure as exc:
        db.rollback()
        pipeline.handle_job_failure(db, job, exc)
        return mark_failed(db, job, code=exc.code, message=exc.message, retryable=exc.retryable)
    except ProviderError as exc:
        db.rollback()
        return mark_failed(db, job, code=exc.code, message=exc.message, retryable=exc.retryable)
    except TranscriptionError as exc:
        db.rollback()
        return mark_failed(db, job, code=exc.code, message=exc.message, retryable=exc.retryable)
    except MediaError as exc:
        db.rollback()
        pipeline.handle_job_failure(db, job, JobFailure(exc.code, exc.message))
        return mark_failed(db, job, code=exc.code, message=exc.message)
    except StorageError as exc:
        db.rollback()
        return mark_failed(db, job, code="storage_error", message=str(exc))
    except Exception as exc:  # pragma: no cover - defensive
        db.rollback()
        logger.exception("Job %s (%s) crashed", job.id, job.job_type)
        from .error_tracking import capture_exception

        capture_exception(exc, where=f"job:{job.job_type}", context={"job_id": job.id})
        return mark_failed(db, job, code="worker_crash", message="The worker hit an error. Try the job again.")

    return mark_succeeded(db, job, output if isinstance(output, dict) else {"result": output})


def run_once(db: Session) -> bool:
    publishing.release_due_scheduled(db)
    job = claim_job(db)
    if job is None:
        return False
    logger.info("Job %s (%s) attempt %s", job.id, job.job_type, job.attempt_count)
    status = execute_job(db, job)
    logger.info("Job %s finished with status %s", job.id, status)
    return True


def schedule_periodic_syncs(db: Session) -> int:
    """Enqueue analytics refresh for connected accounts once per hour."""
    from sqlalchemy import select

    from .constants import CONN_CONNECTED
    from .models import SocialConnection

    created = 0
    connections = list(
        db.scalars(select(SocialConnection).where(SocialConnection.connection_status == CONN_CONNECTED))
    )
    for connection in connections:
        created += analytics.enqueue_syncs_for_connection(db, connection)
    return created


def main() -> None:
    parser = argparse.ArgumentParser(description="Klippd background worker")
    parser.add_argument("--once", action="store_true", help="Process one job then exit.")
    parser.add_argument("--max-jobs", type=int, default=0, help="Stop after N jobs (0 = unlimited).")
    parser.add_argument("--sync-interval", type=int, default=3600, help="Analytics sync interval in seconds.")
    args = parser.parse_args()

    settings = get_settings()
    configure_logging(settings)
    wait_for_database()
    init_db()
    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    logger.info("Worker started (env=%s, database=%s)", settings.app_env, settings.database_url.split("?")[0])
    processed = 0
    last_sync = 0.0

    while not _stop:
        db = SessionLocal()
        try:
            try:
                record_heartbeat(db, settings.worker_name, processed)
            except Exception:  # pragma: no cover - never stop the loop
                logger.exception("Worker heartbeat failed")
            if time.time() - last_sync > args.sync_interval:
                try:
                    count = schedule_periodic_syncs(db)
                    if count:
                        logger.info("Scheduled %s analytics sync job(s)", count)
                except Exception:  # pragma: no cover - never stop the loop
                    logger.exception("Periodic sync scheduling failed")
                last_sync = time.time()

            try:
                expired = reap_timed_out_jobs(db)
                if expired:
                    logger.warning("Marked %s timed-out job(s) as failed", expired)
                stuck = recover_stuck_projects(db)
                if stuck:
                    logger.warning("Recovered %s stuck project(s)", stuck)
            except Exception:  # pragma: no cover - never stop the loop
                logger.exception("Timeout sweep failed")

            worked = run_once(db)
        finally:
            db.close()

        if worked:
            processed += 1
            if args.max_jobs and processed >= args.max_jobs:
                break
            if args.once:
                break
            continue
        if args.once:
            break
        time.sleep(settings.worker_poll_seconds)

    logger.info("Worker stopped after %s job(s)", processed)


if __name__ == "__main__":
    main()

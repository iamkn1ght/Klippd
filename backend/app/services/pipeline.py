"""Clip pipeline handlers. Each function runs inside a worker job."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..constants import (
    ASPECT_RATIOS,
    ASSET_PROCESSING,
    ASSET_READY,
    CLIP_CANDIDATE,
    CLIP_READY_FOR_REVIEW,
    CLIP_RENDERING,
    PROJECT_ANALYSING,
    PROJECT_FAILED,
    PROJECT_GENERATING,
    PROJECT_IMPORTING,
    PROJECT_QUEUED,
    PROJECT_READY_FOR_REVIEW,
)
from ..db import iso, utcnow
from ..errors import JobFailure
from ..jobs import enqueue, job_payload
from ..media import (
    MediaError,
    RenderSpec,
    extract_audio,
    make_proxy,
    probe,
    render_clip,
    validate_render,
    write_srt,
)
from ..models import Asset, Clip, ClipCandidate, ProcessingJob, Project, Transcript, TranscriptSegment
from ..providers.analysis import get_analyzer
from ..providers.transcription import (
    ProviderNotConfigured,
    TranscriptionError,
    get_transcription_provider,
    transcribe_audio,
)
from ..storage import StorageError, get_storage
from .imports import import_url_to_asset
from .projects import project_settings, recompute_project_status

logger_note = "pipeline"


def _handle_media_errors(context: str, exc: MediaError) -> JobFailure:
    return JobFailure(exc.code, f"{context}: {exc.message}", retryable=exc.code in {"media_timeout"})


def _source_asset(db: Session, asset_id: str | None) -> Asset:
    asset = db.get(Asset, asset_id) if asset_id else None
    if asset is None:
        raise JobFailure("asset_missing", "The source asset no longer exists.")
    return asset


def _project(db: Session, job: ProcessingJob) -> Project | None:
    return db.get(Project, job.project_id) if job.project_id else None


def _fail_project(db: Session, job: ProcessingJob, code: str, message: str) -> None:
    project = _project(db, job)
    if project is None:
        return
    project.status = PROJECT_FAILED
    project.error_code = code
    project.error_message = message
    db.commit()


# ------------------------------------------------------------------- probe
def handle_probe_asset(db: Session, job: ProcessingJob) -> dict:
    payload = job_payload(job)
    asset = _source_asset(db, payload.get("asset_id") or job.asset_id)
    asset.processing_status = ASSET_PROCESSING
    db.commit()

    storage = get_storage()
    path = storage.local_path(asset.storage_key)
    try:
        info = probe(path)
    except MediaError as exc:
        asset.processing_status = "failed"
        asset.error_message = exc.message
        db.commit()
        _fail_project(db, job, exc.code, exc.message)
        raise JobFailure(exc.code, exc.message) from exc

    max_minutes = get_settings().max_source_minutes
    if max_minutes and info.duration_ms > max_minutes * 60_000:
        message = f"This video is longer than the {max_minutes} minute limit. Trim it and upload again."
        asset.processing_status = "failed"
        asset.error_message = message
        db.commit()
        _fail_project(db, job, "source_too_long", message)
        raise JobFailure("source_too_long", message)

    asset.duration_ms = info.duration_ms
    asset.width = info.width
    asset.height = info.height
    asset.frame_rate = info.frame_rate
    asset.video_codec = info.video_codec
    asset.audio_codec = info.audio_codec
    asset.processing_status = ASSET_READY
    asset.error_message = None

    project = _project(db, job)
    if project is not None:
        project.status = PROJECT_QUEUED
        project.error_code = None
        project.error_message = None
    db.commit()

    from .usage import record_usage

    record_usage(
        db,
        workspace_id=asset.workspace_id,
        project_id=asset.project_id,
        job_id=job.id,
        kind="source_minute",
        quantity=round((info.duration_ms or 0) / 60000.0, 3),
        note="Source video duration",
    )

    audio_key = f"workspaces/{asset.workspace_id}/projects/{asset.project_id}/audio/{asset.id}.wav"
    enqueue(
        db,
        workspace_id=asset.workspace_id,
        project_id=asset.project_id,
        asset_id=asset.id,
        job_type="make_proxy",
        payload={"asset_id": asset.id, "audio_key": audio_key},
        idempotency_key=f"make_proxy:{asset.id}",
    )
    return {
        "duration_ms": info.duration_ms,
        "width": info.width,
        "height": info.height,
        "has_audio": info.has_audio,
    }


# ------------------------------------------------------- proxy + audio + text
def handle_make_proxy(db: Session, job: ProcessingJob) -> dict:
    """Make a ~720p copy for analysis, then queue audio extraction.

    A failed proxy never stops the pipeline: audio comes from the original.
    """
    payload = job_payload(job)
    asset = _source_asset(db, payload.get("asset_id") or job.asset_id)
    storage = get_storage()
    audio_key = payload.get("audio_key") or (
        f"workspaces/{asset.workspace_id}/projects/{asset.project_id}/audio/{asset.id}.wav"
    )
    made = False
    data: bytes | None = None
    if asset.asset_type == "source_video":
        with tempfile.TemporaryDirectory(dir=get_settings().work_path) as temp_dir:
            target = Path(temp_dir) / "proxy.mp4"
            try:
                make_proxy(storage.local_path(asset.storage_key), target, max_height=720)
                data = target.read_bytes()
            except MediaError:
                data = None
    if data:
        proxy_key = f"workspaces/{asset.workspace_id}/projects/{asset.project_id}/proxy/{asset.id}-720.mp4"
        storage.save_bytes(proxy_key, data)
        proxy = Asset(
            workspace_id=asset.workspace_id,
            project_id=asset.project_id,
            asset_type="proxy_video",
            source_type="generated",
            storage_key=proxy_key,
            original_filename=f"proxy-{asset.original_filename or 'source.mp4'}",
            mime_type="video/mp4",
            file_size=len(data),
            duration_ms=asset.duration_ms,
            processing_status=ASSET_READY,
        )
        db.add(proxy)
        db.flush()
        asset.proxy_asset_id = proxy.id
        db.commit()
        made = True
    enqueue(
        db,
        workspace_id=asset.workspace_id,
        project_id=asset.project_id,
        asset_id=asset.id,
        job_type="extract_audio",
        payload={"asset_id": asset.id, "audio_key": audio_key},
        idempotency_key=f"extract_audio:{asset.id}",
    )
    return {"proxy_asset_id": asset.proxy_asset_id, "made": made}


# ------------------------------------------------------------ audio + text
def handle_extract_audio(db: Session, job: ProcessingJob) -> dict:
    payload = job_payload(job)
    asset = _source_asset(db, payload.get("asset_id") or job.asset_id)
    audio_key = payload.get("audio_key") or f"workspaces/{asset.workspace_id}/audio/{asset.id}.wav"
    storage = get_storage()

    # Use the smaller analysis copy when it exists; fall back to the original.
    proxy = db.get(Asset, asset.proxy_asset_id) if asset.proxy_asset_id else None
    source_asset = proxy if proxy is not None and proxy.deleted_at is None else asset
    with tempfile.TemporaryDirectory(dir=get_settings().work_path) as temp_dir:
        destination = Path(temp_dir) / "audio.wav"
        try:
            extract_audio(storage.local_path(source_asset.storage_key), destination)
        except MediaError as exc:
            raise _handle_media_errors("Audio extraction failed", exc) from exc
        with open(destination, "rb") as handle:
            written = storage.save_stream(
                audio_key,
                handle,
                max_bytes=max(get_settings().max_upload_mb, 512) * 1024 * 1024,
            )

    audio_asset = Asset(
        workspace_id=asset.workspace_id,
        project_id=asset.project_id,
        asset_type="audio",
        storage_key=audio_key,
        original_filename=f"{Path(asset.original_filename or 'audio').stem}.wav",
        mime_type="audio/wav",
        file_size=written,
        duration_ms=asset.duration_ms,
        processing_status=ASSET_READY,
    )
    db.add(audio_asset)

    project = _project(db, job)
    if project is not None:
        project.status = PROJECT_ANALYSING
    db.commit()

    enqueue(
        db,
        workspace_id=asset.workspace_id,
        project_id=asset.project_id,
        asset_id=asset.id,
        job_type="transcribe",
        payload={"asset_id": asset.id, "audio_asset_id": audio_asset.id},
        idempotency_key=f"transcribe:{asset.id}",
    )
    return {"audio_asset_id": audio_asset.id, "size": written}


def handle_transcribe(db: Session, job: ProcessingJob) -> dict:
    payload = job_payload(job)
    asset = _source_asset(db, payload.get("asset_id") or job.asset_id)
    audio_asset = db.get(Asset, payload.get("audio_asset_id")) if payload.get("audio_asset_id") else None
    if audio_asset is None:
        raise JobFailure("audio_missing", "The extracted audio asset is missing.")

    settings = get_settings()
    try:
        provider = get_transcription_provider(settings)
        audio_path = get_storage().local_path(audio_asset.storage_key)
        with tempfile.TemporaryDirectory(dir=settings.work_path) as temp_dir:
            result = transcribe_audio(provider, audio_path, Path(temp_dir))
    except ProviderNotConfigured as exc:
        _fail_project(db, job, exc.code, exc.message)
        raise JobFailure(exc.code, exc.message) from exc
    except TranscriptionError as exc:
        if not exc.retryable:
            _fail_project(db, job, exc.code, exc.message)
        raise JobFailure(exc.code, exc.message, retryable=exc.retryable) from exc
    except MediaError as exc:
        _fail_project(db, job, exc.code, exc.message)
        raise JobFailure(exc.code, exc.message) from exc

    transcript = Transcript(
        asset_id=asset.id,
        workspace_id=asset.workspace_id,
        language=result.language,
        full_text=" ".join(segment["text"] for segment in result.segments),
        provider=result.provider,
        status="completed" if result.segments else "empty",
        error_message=result.note,
    )
    db.add(transcript)
    db.flush()
    for segment in result.segments:
        db.add(
            TranscriptSegment(
                transcript_id=transcript.id,
                start_ms=int(segment["start_ms"]),
                end_ms=int(segment["end_ms"]),
                text=str(segment["text"]).strip(),
            )
        )
    db.commit()

    if not result.segments:
        message = result.note or "The transcription provider returned no speech."
        _fail_project(db, job, "no_speech_detected", message)
        raise JobFailure("no_speech_detected", message)

    enqueue(
        db,
        workspace_id=asset.workspace_id,
        project_id=asset.project_id,
        asset_id=asset.id,
        job_type="analyse",
        payload={"asset_id": asset.id, "transcript_id": transcript.id},
        idempotency_key=f"analyse:{transcript.id}",
    )
    from .usage import record_usage

    record_usage(
        db,
        workspace_id=asset.workspace_id,
        project_id=asset.project_id,
        job_id=job.id,
        kind="transcribe_minute",
        quantity=round((audio_asset.duration_ms or asset.duration_ms or 0) / 60000.0, 3),
        note=f"Transcription with {result.provider}",
    )
    return {"transcript_id": transcript.id, "segments": len(result.segments), "provider": result.provider}


# --------------------------------------------------------------- analysis
def handle_analyse(db: Session, job: ProcessingJob) -> dict:
    payload = job_payload(job)
    asset = _source_asset(db, payload.get("asset_id") or job.asset_id)
    project = _project(db, job)
    if project is None:
        raise JobFailure("project_missing", "The project no longer exists.")

    transcript = db.get(Transcript, payload.get("transcript_id")) if payload.get("transcript_id") else None
    if transcript is None:
        transcript = db.scalar(
            select(Transcript).where(Transcript.asset_id == asset.id).order_by(Transcript.created_at.desc())
        )
    if transcript is None:
        raise JobFailure("transcript_missing", "The transcript is missing, so no clips can be suggested.")

    settings = project_settings(project)
    start_setting = settings.get("source_start_seconds")
    end_setting = settings.get("source_end_seconds")
    range_start_ms = int(float(start_setting) * 1000) if start_setting is not None else 0
    range_end_ms = int(float(end_setting) * 1000) if end_setting is not None else None
    segments = [
        {"start_ms": item.start_ms, "end_ms": item.end_ms, "text": item.text}
        for item in db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.transcript_id == transcript.id)
            .order_by(TranscriptSegment.start_ms)
        )
        if (range_end_ms is None or item.start_ms < range_end_ms) and item.end_ms > range_start_ms
    ]
    analyzer = get_analyzer()
    candidates, note = analyzer.analyse(
        segments,
        target_clips=int(settings["target_clips"]),
        min_ms=int(settings["min_clip_seconds"]) * 1000,
        max_ms=int(settings["max_clip_seconds"]) * 1000,
    )
    if range_start_ms or range_end_ms is not None:
        upper = range_end_ms if range_end_ms is not None else 10**15
        candidates = [
            candidate
            for candidate in candidates
            if candidate.start_ms >= range_start_ms and candidate.end_ms <= upper
        ]
        if not candidates:
            note = "No usable clips were found inside the chosen time range."
    if not candidates:
        message = note or "No usable clips were found in this video."
        _fail_project(db, job, "no_candidates", message)
        raise JobFailure("no_candidates", message)

    # Replace previous candidates and clips only when this is the first pass.
    existing = db.scalar(select(ClipCandidate).where(ClipCandidate.project_id == project.id))
    if existing is not None:
        return {"candidates": 0, "note": "Candidates already exist for this project."}

    project.status = PROJECT_GENERATING
    db.commit()

    created: list[str] = []
    for rank, candidate in enumerate(candidates, start=1):
        row = ClipCandidate(
            project_id=project.id,
            workspace_id=project.workspace_id,
            start_ms=candidate.start_ms,
            end_ms=candidate.end_ms,
            title=candidate.title,
            rationale=candidate.rationale,
            transcript_excerpt=candidate.transcript_excerpt,
            score=candidate.score,
            rank=rank,
            status="candidate",
        )
        db.add(row)
        db.flush()
        clip = Clip(
            workspace_id=project.workspace_id,
            project_id=project.id,
            candidate_id=row.id,
            asset_id=asset.id,
            title=candidate.title,
            start_ms=candidate.start_ms,
            end_ms=candidate.end_ms,
            duration_ms=candidate.end_ms - candidate.start_ms,
            aspect_ratio=str(settings["aspect_ratio"]),
            status=CLIP_RENDERING,
        )
        db.add(clip)
        db.flush()
        created.append(clip.id)
        enqueue(
            db,
            workspace_id=project.workspace_id,
            project_id=project.id,
            job_type="render_clip",
            payload={"clip_id": clip.id},
            idempotency_key=f"render_clip:{clip.id}",
            commit=False,
        )
    db.commit()
    return {"candidates": len(created), "note": note, "clip_ids": created}


# ------------------------------------------------------------------ render
def _transcript_segments(db: Session, project_id: str) -> list[dict]:
    asset = db.scalar(
        select(Asset)
        .where(Asset.project_id == project_id, Asset.asset_type == "source_video")
        .order_by(Asset.created_at.desc())
    )
    if asset is None:
        return []
    transcript = db.scalar(
        select(Transcript).where(Transcript.asset_id == asset.id).order_by(Transcript.created_at.desc())
    )
    if transcript is None:
        return []
    return [
        {"start_ms": item.start_ms, "end_ms": item.end_ms, "text": item.text}
        for item in db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.transcript_id == transcript.id)
            .order_by(TranscriptSegment.start_ms)
        )
    ]


def handle_render_clip(db: Session, job: ProcessingJob) -> dict:
    payload = job_payload(job)
    clip = db.get(Clip, payload.get("clip_id"))
    if clip is None:
        raise JobFailure("clip_missing", "The clip no longer exists.")
    project = db.get(Project, clip.project_id)
    if project is None:
        raise JobFailure("project_missing", "The project no longer exists.")
    asset = _source_asset(db, clip.asset_id)
    segments = _transcript_segments(db, project.id)

    settings = project_settings(project)
    edit_config = {
        "start_ms": clip.start_ms,
        "end_ms": clip.end_ms,
        "aspect_ratio": clip.aspect_ratio,
        "caption_style": settings.get("caption_style", "default"),
        "crop_x": None,
    }

    # Campaign overlay: a logo or mark burned into the clip.
    from ..models import Campaign

    campaign = db.get(Campaign, project.campaign_id) if project.campaign_id else None
    overlay_asset = None
    # Overlays are off unless the campaign brief allows them (default off).
    if campaign is not None and campaign.overlay_asset_id and campaign.overlay_allowed:
        overlay_asset = db.get(Asset, campaign.overlay_asset_id)
        if overlay_asset is not None and overlay_asset.deleted_at is None:
            edit_config["overlay_asset_id"] = overlay_asset.id
            edit_config["overlay_position"] = campaign.overlay_position
        else:
            edit_config["overlay_skipped"] = "The campaign overlay asset is missing."
            overlay_asset = None
    elif campaign is not None and campaign.overlay_asset_id:
        edit_config["overlay_skipped"] = "This campaign does not allow an overlay."
    if clip.approved_at is not None and clip.approved_version_id and clip.current_version_id != clip.approved_version_id:
        # Editing revoked approval; the clip returns to review until re-approved.
        clip.status = CLIP_READY_FOR_REVIEW

    width, height = ASPECT_RATIOS.get(clip.aspect_ratio, ASPECT_RATIOS["9:16"])
    storage = get_storage()
    version_number = len(clip.versions) + 1

    with tempfile.TemporaryDirectory(dir=get_settings().work_path) as temp_dir:
        subtitle_path = Path(temp_dir) / "captions.srt"
        write_srt(segments, clip.start_ms, subtitle_path)
        output_path = Path(temp_dir) / f"clip-v{version_number}.mp4"
        overlay_path = None
        if overlay_asset is not None:
            try:
                overlay_path = storage.local_path(overlay_asset.storage_key)
            except Exception:
                overlay_path = None
                edit_config["overlay_skipped"] = "The campaign overlay file could not be read."
        spec = RenderSpec(
            source=storage.local_path(asset.storage_key),
            destination=output_path,
            start_ms=clip.start_ms,
            end_ms=clip.end_ms,
            width=width,
            height=height,
            subtitle_path=subtitle_path if segments else None,
            crop_x=edit_config.get("crop_x"),
            overlay_path=overlay_path,
            overlay_position=campaign.overlay_position if campaign is not None else "bottom-right",
        )
        try:
            burned = render_clip(spec, burn_captions=bool(segments))
            info = validate_render(output_path, clip.end_ms - clip.start_ms, width, height)
        except MediaError as exc:
            raise _handle_media_errors("Rendering failed", exc) from exc
        data = output_path.read_bytes()

    rendered_key = (
        f"workspaces/{clip.workspace_id}/projects/{project.id}/clips/{clip.id}/v{version_number}.mp4"
    )
    storage.save_bytes(rendered_key, data)
    rendered_asset = Asset(
        workspace_id=clip.workspace_id,
        project_id=project.id,
        asset_type="rendered_clip",
        storage_key=rendered_key,
        original_filename=f"{clip.title[:60]}.mp4",
        mime_type="video/mp4",
        file_size=len(data),
        duration_ms=info.duration_ms,
        width=info.width,
        height=info.height,
        frame_rate=info.frame_rate,
        video_codec=info.video_codec,
        audio_codec=info.audio_codec,
        processing_status=ASSET_READY,
    )
    db.add(rendered_asset)
    db.flush()

    from ..models import EditVersion

    edit_config["captions_burned"] = burned
    version = EditVersion(
        clip_id=clip.id,
        version_number=version_number,
        edit_config_json=json.dumps(edit_config, sort_keys=True),
        rendered_asset_id=rendered_asset.id,
        created_by=clip.approved_by or project.created_by,
    )
    db.add(version)
    db.flush()

    clip.rendered_asset_id = rendered_asset.id
    clip.current_version_id = version.id
    clip.duration_ms = clip.end_ms - clip.start_ms
    clip.error_message = None
    if clip.status == CLIP_RENDERING or clip.status == CLIP_CANDIDATE:
        clip.status = CLIP_READY_FOR_REVIEW
    db.commit()

    # Derive the project state from its clips. While any clip renders, it stays generating.
    if project.status in {PROJECT_GENERATING, PROJECT_IMPORTING, PROJECT_ANALYSING}:
        project.error_code = None
        project.error_message = None
        db.commit()
        recompute_project_status(db, project)

    from .usage import record_usage

    record_usage(
        db,
        workspace_id=clip.workspace_id,
        project_id=project.id,
        job_id=job.id,
        kind="render_minute",
        quantity=round((info.duration_ms or 0) / 60000.0, 3),
        note="Clip render",
    )
    return {
        "clip_id": clip.id,
        "version_id": version.id,
        "asset_id": rendered_asset.id,
        "duration_ms": info.duration_ms,
        "captions_burned": burned,
        "overlay_applied": bool(overlay_asset is not None and overlay_path is not None),
    }


def handle_job_failure(db: Session, job: ProcessingJob, failure: JobFailure) -> None:
    if not failure.retryable:
        _fail_project(db, job, failure.code, failure.message)


HANDLERS = {
    "import_url": import_url_to_asset,
    "probe_asset": handle_probe_asset,
    "make_proxy": handle_make_proxy,
    "extract_audio": handle_extract_audio,
    "transcribe": handle_transcribe,
    "analyse": handle_analyse,
    "render_clip": handle_render_clip,
}

_ = (StorageError, iso, ASSET_PROCESSING, PROJECT_FAILED, utcnow)

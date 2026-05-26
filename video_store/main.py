from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .cleanup import VideoCleaner
from .config import Settings
from .database import MetadataStore, VideoRecord

LOGGER = logging.getLogger(__name__)
CHUNK_SIZE = 1024 * 1024
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
VIDEO_EXTENSIONS = {
    ".3g2",
    ".3gp",
    ".avi",
    ".flv",
    ".m4v",
    ".mkv",
    ".mov",
    ".mp4",
    ".mpeg",
    ".mpg",
    ".ogv",
    ".webm",
    ".wmv",
}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    store = MetadataStore(settings.database_path)
    cleaner = VideoCleaner(
        storage_dir=settings.storage_dir,
        store=store,
        max_storage_bytes=settings.max_storage_bytes,
        min_free_bytes=settings.min_free_bytes,
    )

    async def require_api_key(x_api_key: Annotated[str | None, Header()] = None) -> None:
        if settings.api_key and x_api_key != settings.api_key:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing or invalid X-API-Key header",
            )

    auth_dependency = Depends(require_api_key)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.storage_dir.mkdir(parents=True, exist_ok=True)
        store.initialize()
        cleaner.run_once()
        cleanup_task = asyncio.create_task(_cleanup_loop(cleaner, settings.cleanup_interval_seconds))
        app.state.settings = settings
        app.state.store = store
        app.state.cleaner = cleaner
        try:
            yield
        finally:
            cleanup_task.cancel()
            try:
                await cleanup_task
            except asyncio.CancelledError:
                pass

    app = FastAPI(
        title="Local Video Store",
        description="Upload and manage local video files with automatic retention cleanup.",
        version="0.1.0",
        lifespan=lifespan,
    )

    if settings.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.allowed_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["*"],
        )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/videos", dependencies=[auth_dependency], status_code=status.HTTP_201_CREATED)
    async def upload_video(
        request: Request,
        file: Annotated[UploadFile, File(description="Video file to store")],
        ttl_days: Annotated[
            int | None,
            Query(
                ge=1,
                le=3650,
                description="Optional per-file retention period. Defaults to VIDEO_RETENTION_DAYS.",
            ),
        ] = None,
    ) -> dict[str, object]:
        _reject_non_video(file)
        _reject_too_large_header(request, settings.max_upload_bytes)

        now = int(time.time())
        video_id = uuid.uuid4().hex
        original_filename = file.filename or f"{video_id}.video"
        safe_name = _safe_filename(original_filename, settings.allow_unsafe_filenames)
        stored_filename = f"{video_id}_{safe_name}"
        destination = settings.storage_dir / stored_filename
        temp_destination = destination.with_suffix(destination.suffix + ".part")
        retention_days = ttl_days if ttl_days is not None else settings.retention_days
        expires_at = now + retention_days * 24 * 60 * 60 if retention_days > 0 else None

        size_bytes = await _write_upload(
            upload=file,
            destination=temp_destination,
            max_upload_bytes=settings.max_upload_bytes,
        )
        temp_destination.replace(destination)

        record = VideoRecord(
            id=video_id,
            original_filename=original_filename,
            stored_filename=stored_filename,
            content_type=file.content_type or "application/octet-stream",
            size_bytes=size_bytes,
            uploaded_at=now,
            expires_at=expires_at,
        )

        try:
            store.create(record)
        except Exception:
            destination.unlink(missing_ok=True)
            raise

        cleaner.run_once()
        return _record_response(record)

    @app.get("/videos", dependencies=[auth_dependency])
    def list_videos(
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, object]:
        records = store.list(limit=limit, offset=offset)
        return {"items": [_record_response(record) for record in records]}

    @app.get("/videos/{video_id}", dependencies=[auth_dependency])
    def get_video_metadata(video_id: str) -> dict[str, object]:
        record = _get_existing_record(store, settings.storage_dir, video_id)
        return _record_response(record)

    @app.get("/videos/{video_id}/download", dependencies=[auth_dependency])
    def download_video(video_id: str) -> FileResponse:
        record = _get_existing_record(store, settings.storage_dir, video_id)
        return FileResponse(
            path=settings.storage_dir / record.stored_filename,
            media_type=record.content_type,
            filename=record.original_filename,
        )

    @app.delete("/videos/{video_id}", dependencies=[auth_dependency], status_code=status.HTTP_204_NO_CONTENT)
    def delete_video(video_id: str) -> None:
        record = _get_existing_record(store, settings.storage_dir, video_id)
        (settings.storage_dir / record.stored_filename).unlink(missing_ok=True)
        store.delete(record.id)

    @app.post("/cleanup", dependencies=[auth_dependency])
    def run_cleanup() -> dict[str, object]:
        report = cleaner.run_once()
        return {
            "expired_deleted": report.expired_deleted,
            "quota_deleted": report.quota_deleted,
            "missing_files_removed": report.missing_files_removed,
            "deleted_ids": report.deleted_ids,
        }

    return app


async def _cleanup_loop(cleaner: VideoCleaner, interval_seconds: int) -> None:
    while True:
        await asyncio.sleep(max(interval_seconds, 1))
        try:
            cleaner.run_once()
        except Exception:
            LOGGER.exception("Scheduled video cleanup failed")


def _reject_non_video(file: UploadFile) -> None:
    suffix = Path(file.filename or "").suffix.lower()
    content_type = file.content_type or ""
    if content_type.startswith("video/") or suffix in VIDEO_EXTENSIONS:
        return
    raise HTTPException(
        status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        detail="Only video uploads are accepted",
    )


def _reject_too_large_header(request: Request, max_upload_bytes: int | None) -> None:
    if max_upload_bytes is None:
        return
    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Upload exceeds configured limit of {max_upload_bytes} bytes",
        )


async def _write_upload(
    *,
    upload: UploadFile,
    destination: Path,
    max_upload_bytes: int | None,
) -> int:
    size_bytes = 0
    try:
        with destination.open("wb") as output:
            while True:
                chunk = await upload.read(CHUNK_SIZE)
                if not chunk:
                    break
                size_bytes += len(chunk)
                if max_upload_bytes is not None and size_bytes > max_upload_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=f"Upload exceeds configured limit of {max_upload_bytes} bytes",
                    )
                output.write(chunk)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    finally:
        await upload.close()
    return size_bytes


def _safe_filename(filename: str, allow_unsafe: bool) -> str:
    if allow_unsafe:
        return Path(filename).name
    name = SAFE_FILENAME_RE.sub("_", Path(filename).name).strip("._")
    return name or "video"


def _get_existing_record(store: MetadataStore, storage_dir: Path, video_id: str) -> VideoRecord:
    record = store.get(video_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")
    if not (storage_dir / record.stored_filename).exists():
        store.delete(record.id)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video file is missing")
    return record


def _record_response(record: VideoRecord) -> dict[str, object]:
    return {
        "id": record.id,
        "original_filename": record.original_filename,
        "content_type": record.content_type,
        "size_bytes": record.size_bytes,
        "uploaded_at": record.uploaded_at,
        "expires_at": record.expires_at,
        "download_url": f"/videos/{record.id}/download",
    }


app = create_app()

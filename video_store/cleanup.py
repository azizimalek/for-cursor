from __future__ import annotations

import logging
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from .database import MetadataStore, VideoRecord

LOGGER = logging.getLogger(__name__)


@dataclass
class CleanupReport:
    expired_deleted: int = 0
    quota_deleted: int = 0
    missing_files_removed: int = 0
    deleted_ids: list[str] = field(default_factory=list)

    @property
    def total_deleted(self) -> int:
        return self.expired_deleted + self.quota_deleted + self.missing_files_removed


class VideoCleaner:
    def __init__(
        self,
        *,
        storage_dir: Path,
        store: MetadataStore,
        max_storage_bytes: int | None,
        min_free_bytes: int | None,
    ):
        self.storage_dir = storage_dir
        self.store = store
        self.max_storage_bytes = max_storage_bytes
        self.min_free_bytes = min_free_bytes

    def run_once(self, now: int | None = None) -> CleanupReport:
        now = now or int(time.time())
        report = CleanupReport()

        expired = self.store.expired(now)
        for record in expired:
            if self._delete_record(record):
                report.expired_deleted += 1
                report.deleted_ids.append(record.id)
            else:
                report.missing_files_removed += 1
                report.deleted_ids.append(record.id)

        records = self.store.oldest_first()
        total_size = self.store.total_size()

        for record in records:
            if record.id in report.deleted_ids:
                continue
            if not self._needs_more_space(total_size):
                break
            if self._delete_record(record):
                total_size -= record.size_bytes
                report.quota_deleted += 1
                report.deleted_ids.append(record.id)
            else:
                total_size -= record.size_bytes
                report.missing_files_removed += 1
                report.deleted_ids.append(record.id)

        if report.total_deleted:
            LOGGER.info(
                "Video cleanup removed %s expired, %s quota, and %s missing records",
                report.expired_deleted,
                report.quota_deleted,
                report.missing_files_removed,
            )

        return report

    def _delete_record(self, record: VideoRecord) -> bool:
        file_path = self.storage_dir / record.stored_filename
        deleted_file = False
        try:
            file_path.unlink()
            deleted_file = True
        except FileNotFoundError:
            LOGGER.warning("Video file was missing during cleanup: %s", file_path)
        except OSError:
            LOGGER.exception("Failed to delete video file: %s", file_path)
            raise
        finally:
            self.store.delete(record.id)
        return deleted_file

    def _needs_more_space(self, current_total_size: int) -> bool:
        if self.max_storage_bytes is not None and current_total_size > self.max_storage_bytes:
            return True

        if self.min_free_bytes is not None:
            usage = shutil.disk_usage(self.storage_dir)
            if usage.free < self.min_free_bytes:
                return True

        return False

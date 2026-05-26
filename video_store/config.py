from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path


_BYTE_UNITS = {
    "": 1,
    "b": 1,
    "kb": 1000,
    "mb": 1000**2,
    "gb": 1000**3,
    "tb": 1000**4,
    "kib": 1024,
    "mib": 1024**2,
    "gib": 1024**3,
    "tib": 1024**4,
}


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return value


def parse_bool(value: str | bool | None, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean value: {value!r}")


def parse_bytes(value: str | int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, int):
        return value

    normalized = value.strip().lower()
    if normalized in {"", "0", "none", "disabled"}:
        return None

    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([a-z]+)?", normalized)
    if not match:
        raise ValueError(f"Invalid byte size: {value!r}")

    number_text, unit = match.groups()
    unit = unit or ""
    if unit not in _BYTE_UNITS:
        raise ValueError(f"Invalid byte unit in {value!r}")
    return int(float(number_text) * _BYTE_UNITS[unit])


def parse_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    storage_dir: Path
    database_path: Path
    api_key: str | None
    retention_days: int
    max_upload_bytes: int | None
    max_storage_bytes: int | None
    min_free_bytes: int | None
    cleanup_interval_seconds: int
    allowed_origins: list[str]
    allow_unsafe_filenames: bool

    @classmethod
    def from_env(cls) -> "Settings":
        data_dir = Path(_env("VIDEO_DATA_DIR", "./data") or "./data")
        storage_dir = Path(_env("VIDEO_STORAGE_DIR") or data_dir / "videos")
        database_path = Path(_env("VIDEO_DATABASE_PATH") or data_dir / "videos.db")

        return cls(
            storage_dir=storage_dir,
            database_path=database_path,
            api_key=_env("VIDEO_API_KEY"),
            retention_days=int(_env("VIDEO_RETENTION_DAYS", "30") or "30"),
            max_upload_bytes=parse_bytes(_env("VIDEO_MAX_UPLOAD_BYTES", "10GiB")),
            max_storage_bytes=parse_bytes(_env("VIDEO_MAX_STORAGE_BYTES")),
            min_free_bytes=parse_bytes(_env("VIDEO_MIN_FREE_BYTES", "5GiB")),
            cleanup_interval_seconds=int(_env("VIDEO_CLEANUP_INTERVAL_SECONDS", "3600") or "3600"),
            allowed_origins=parse_csv(_env("VIDEO_ALLOWED_ORIGINS")),
            allow_unsafe_filenames=parse_bool(_env("VIDEO_ALLOW_UNSAFE_FILENAMES"), default=False),
        )

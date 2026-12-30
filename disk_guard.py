"""Disk-space helpers for the ContentOS pipeline."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

STORAGE_PAUSE_EXIT_CODE = 75
DEFAULT_MIN_FREE_BYTES = 1536 * 1024 * 1024  # 1.5 GiB
DEFAULT_RENDER_HEADROOM_BYTES = 400 * 1024 * 1024
DOWNLOAD_PEAK_FACTOR = 2.2  # separate A/V streams plus merged file


class StoragePause(RuntimeError):
    """Raised when a download or render should wait for free disk space."""


def _env_bytes(name: str, fallback: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return fallback
    try:
        value = int(float(raw))
    except ValueError:
        return fallback
    return value if value >= 0 else fallback


def min_free_bytes() -> int:
    return _env_bytes("DISK_MIN_FREE_BYTES", DEFAULT_MIN_FREE_BYTES)


def render_headroom_bytes() -> int:
    return _env_bytes("DISK_RENDER_HEADROOM_BYTES", DEFAULT_RENDER_HEADROOM_BYTES)


def disk_usage(path: str | os.PathLike[str] | None = None) -> shutil._ntuple_diskusage:
    target = Path(path or os.environ.get("DATA_DIR") or os.environ.get("DOWNLOADS_DIR") or ".")
    probe = target if target.exists() else target.parent if target.parent.exists() else Path(".")
    return shutil.disk_usage(probe)


def free_bytes(path: str | os.PathLike[str] | None = None) -> int:
    return int(disk_usage(path).free)


def required_bytes_for_download(estimated_bytes: int | None) -> int:
    headroom = max(min_free_bytes(), render_headroom_bytes())
    if estimated_bytes and estimated_bytes > 0:
        peak = int(estimated_bytes * DOWNLOAD_PEAK_FACTOR) + render_headroom_bytes()
        return max(headroom, peak)
    return max(headroom, min_free_bytes())


def ensure_free_space(path: str | os.PathLike[str] | None, needed_bytes: int, action: str) -> None:
    available = free_bytes(path)
    if available >= needed_bytes:
        return
    raise StoragePause(
        f"CONTENTOS_STORAGE_PAUSE: need {needed_bytes} bytes free to {action}, "
        f"only {available} bytes available"
    )


def is_no_space_error(exc: BaseException) -> bool:
    if isinstance(exc, StoragePause):
        return True
    err_no = getattr(exc, "errno", None)
    if err_no in (28, -28):
        return True
    text = str(exc).lower()
    return "no space left" in text or "enospc" in text or "errno 28" in text

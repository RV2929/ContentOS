"""
Portable path, font, and credential helpers for ContentOS.

Environment variables override defaults. Local file-based credentials and the
legacy clips/downloads layout continue to work when those variables are unset.
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _env_path(name: str) -> Path | None:
    raw = os.environ.get(name, "").strip()
    return Path(raw).expanduser() if raw else None


def data_dir() -> Path:
    """Runtime JSON/state directory. Defaults to dashboard/ for local use."""
    return _env_path("DATA_DIR") or (ROOT / "dashboard")


def clips_base_dir() -> Path:
    """Root clips directory (channel subfolders live under this)."""
    env = _env_path("CLIPS_BASE_DIR")
    if env:
        return env
    # Backward compatible with the previous Mac Desktop layout when present.
    home = os.environ.get("HOME", "")
    legacy = Path(home) / "Desktop" / "ContentOS" / "clips" if home else None
    if legacy and legacy.exists():
        return legacy
    return ROOT / "clips"


def downloads_dir() -> Path:
    return _env_path("DOWNLOADS_DIR") or (ROOT / "downloads")


def dashboard_dir() -> Path:
    return ROOT / "dashboard"


def thumbnails_dir() -> Path:
    return dashboard_dir() / "public" / "thumbnails"


def schedule_file() -> Path:
    return data_dir() / "schedule.json"


def credentials_file() -> Path:
    return data_dir() / "yt-credentials.json"


def tokens_file_for(account_id: str) -> Path:
    return data_dir() / f"yt-tokens-{account_id}.json"


_FONT_CANDIDATES = [
    os.environ.get("FONT_PATH", "").strip(),
    os.environ.get("WATERMARK_FONT", "").strip(),
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial.ttf",
]


def resolve_font_path() -> str:
    """Return the first existing TTF path from env, Linux fonts, then macOS."""
    for candidate in _FONT_CANDIDATES:
        if candidate and os.path.isfile(candidate):
            return candidate
    return "DejaVuSans.ttf"


def resolve_font_name() -> str:
    path = resolve_font_path().lower()
    if "liberation" in path:
        return "Liberation Sans"
    if "dejavu" in path:
        return "DejaVu Sans"
    if "arial" in path:
        return "Arial"
    return os.environ.get("FONT_NAME", "DejaVu Sans")


def resolve_fonts_dir() -> str:
    env = os.environ.get("FONTS_DIR", "").strip()
    if env and os.path.isdir(env):
        return env
    font = resolve_font_path()
    if os.path.isfile(font):
        return str(Path(font).parent)
    for directory in (
        "/usr/share/fonts/truetype/liberation",
        "/usr/share/fonts/truetype/dejavu",
        "/usr/share/fonts",
        "/Library/Fonts",
    ):
        if os.path.isdir(directory):
            return directory
    return ""


def ffmpeg_bin() -> str:
    env = os.environ.get("FFMPEG_PATH", "").strip()
    if env:
        return env
    from shutil import which

    found = which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def python_bin() -> str:
    env = os.environ.get("CONTENTOS_PYTHON", "").strip()
    if env:
        return env
    venv = ROOT / "venv" / "bin" / "python"
    if venv.exists():
        return str(venv)
    return "python3"

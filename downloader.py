"""
Step 1 — Download a YouTube video using yt-dlp.
Downloads the best available quality up to 1080p and saves it to DOWNLOADS_DIR.
"""

from __future__ import annotations

import base64
import os
import sys
import tempfile

from disk_guard import StoragePause, ensure_free_space, is_no_space_error, required_bytes_for_download
from paths import downloads_dir, ffmpeg_bin

DOWNLOADS_DIR = str(downloads_dir())

# Prefer 1080p mp4/m4a, then fall back to any best video+audio pair or muxed best.
FORMAT_SELECTOR = (
    "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/"
    "bestvideo[height<=1080]+bestaudio/"
    "bestvideo+bestaudio/best"
)
FORMAT_FALLBACK = "bestvideo+bestaudio/best"


def _pot_provider_url() -> str:
    return (
        os.environ.get("BGUTIL_POT_URL", "").strip()
        or os.environ.get("YT_POT_PROVIDER_URL", "").strip()
    )


def _configure_ytdlp_plugins() -> None:
    """Load the bgutil plugin only when a provider URL is explicitly configured."""
    if _pot_provider_url():
        os.environ.pop("YTDLP_NO_PLUGINS", None)
    else:
        os.environ["YTDLP_NO_PLUGINS"] = "1"


def _cookies_file() -> str | None:
    raw = os.environ.get("YT_COOKIES_B64", "").strip()
    if raw:
        data = base64.b64decode(raw)
        fd, path = tempfile.mkstemp(prefix="contentos_yt_cookies_", suffix=".txt")
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        print("[downloader] Loaded YouTube cookies from YT_COOKIES_B64")
        return path
    path = os.environ.get("YT_COOKIES_FILE", "").strip()
    if path and os.path.isfile(path):
        print("[downloader] Loaded YouTube cookies from YT_COOKIES_FILE")
        return path
    return None


def _ydl_opts(format_selector: str | None = None) -> dict:
    ffmpeg = ffmpeg_bin()
    ffmpeg_location = os.path.dirname(ffmpeg) if os.path.isfile(ffmpeg) else ffmpeg

    opts = {
        "format": format_selector or FORMAT_SELECTOR,
        "merge_output_format": "mp4",
        "outtmpl": os.path.join(DOWNLOADS_DIR, "%(title)s.%(ext)s"),
        "ffmpeg_location": ffmpeg_location,
        "quiet": False,
        "no_warnings": False,
        "retries": 5,
        "fragment_retries": 5,
        "extractor_retries": 3,
        # Deno is yt-dlp's default JS runtime; Node is the container fallback.
        "js_runtimes": {"deno": {}, "node": {}},
        # Used only if the installed yt-dlp-ejs package is missing or too old.
        "remote_components": ["ejs:github"],
    }

    proxy = os.environ.get("YT_PROXY", "").strip()
    if proxy:
        opts["proxy"] = proxy

    cookies = _cookies_file()
    if cookies:
        opts["cookiefile"] = cookies

    extractor_args = {}
    pot_url = _pot_provider_url()
    if pot_url:
        extractor_args["youtubepot-bgutilhttp"] = {"base_url": [pot_url]}
    player_client = os.environ.get("YT_PLAYER_CLIENT", "").strip()
    if player_client:
        extractor_args["youtube"] = {"player_client": player_client.split(",")}
    if extractor_args:
        opts["extractor_args"] = extractor_args

    return opts


def _estimate_download_bytes(url: str, opts: dict) -> int | None:
    import yt_dlp

    probe_opts = dict(opts)
    probe_opts["skip_download"] = True
    probe_opts["quiet"] = True
    try:
        with yt_dlp.YoutubeDL(probe_opts) as ydl:
            info = ydl.extract_info(url, download=False) or {}
    except Exception as exc:
        print(f"[downloader] Could not estimate download size ({exc})")
        return None

    for key in ("filesize", "filesize_approx"):
        value = info.get(key)
        if isinstance(value, (int, float)) and value > 0:
            return int(value)

    total = 0
    for fmt in info.get("requested_formats") or []:
        size = fmt.get("filesize") or fmt.get("filesize_approx") or 0
        if isinstance(size, (int, float)) and size > 0:
            total += int(size)
    if total > 0:
        return total

    duration = info.get("duration") or 0
    tbr = info.get("tbr") or 0
    if duration and tbr:
        return int(float(duration) * float(tbr) * 1000 / 8)
    return None


def cleanup_download_artifacts(downloads_dir: str | None = None) -> list[str]:
    """Remove leftover source, partial, and sidecar files from DOWNLOADS_DIR."""
    target = downloads_dir or DOWNLOADS_DIR
    deleted: list[str] = []
    if not os.path.isdir(target):
        return deleted
    protected = ("cookie", "token", "credential", "schedule", "queue", "state", "config")
    suffixes = (
        ".mp4", ".m4a", ".webm", ".mkv", ".mov", ".part", ".ytdl", ".temp", ".wav",
        ".transcript.json", ".transcript.partial.json", ".clips.json",
    )
    for name in os.listdir(target):
        path = os.path.join(target, name)
        if not os.path.isfile(path):
            continue
        lower = name.lower()
        if any(token in lower for token in protected):
            continue
        if not (lower.endswith(suffixes) or ".f" in lower or lower.endswith(".part")):
            continue
        try:
            os.unlink(path)
            deleted.append(name)
        except OSError as exc:
            print(f"[downloader] Could not delete leftover {name}: {exc}")
    return deleted


def _download_with_opts(url: str, opts: dict) -> tuple[str, dict]:
    import yt_dlp

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        filename = ydl.prepare_filename(info)
        if not filename.endswith(".mp4"):
            filename = os.path.splitext(filename)[0] + ".mp4"

    if not os.path.exists(filename):
        raise FileNotFoundError(f"Expected output file not found: {filename}")

    size_mb = os.path.getsize(filename) / (1024 * 1024)
    print(f"\n✓ Downloaded: {os.path.basename(filename)} ({size_mb:.1f} MB)")

    video_meta = {
        "title": info.get("title") or "",
        "description": info.get("description") or "",
        "uploader": info.get("uploader") or info.get("channel") or "",
    }
    return filename, video_meta


def download_video(url: str) -> tuple[str, dict]:
    """Download a YouTube video. Returns (path to saved file, video metadata)."""
    os.makedirs(DOWNLOADS_DIR, exist_ok=True)
    _configure_ytdlp_plugins()

    opts = _ydl_opts()
    estimated = _estimate_download_bytes(url, opts)
    needed = required_bytes_for_download(estimated)
    try:
        ensure_free_space(DOWNLOADS_DIR, needed, "download a source video")
    except StoragePause:
        cleanup_download_artifacts()
        raise

    try:
        return _download_with_opts(url, opts)
    except Exception as exc:
        cleanup_download_artifacts()
        if is_no_space_error(exc):
            raise StoragePause(f"CONTENTOS_STORAGE_PAUSE: {exc}") from exc
        message = str(exc).lower()
        if "requested format is not available" not in message and "no video formats" not in message:
            raise
        print("[downloader] Primary format unavailable — retrying with bestvideo+bestaudio/best")
        fallback = _ydl_opts(FORMAT_FALLBACK)
        try:
            ensure_free_space(DOWNLOADS_DIR, required_bytes_for_download(estimated), "download a source video")
            return _download_with_opts(url, fallback)
        except Exception as fallback_exc:
            cleanup_download_artifacts()
            if is_no_space_error(fallback_exc):
                raise StoragePause(f"CONTENTOS_STORAGE_PAUSE: {fallback_exc}") from fallback_exc
            raise


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python downloader.py <youtube_url>")
        sys.exit(1)

    url = sys.argv[1]
    print(f"Downloading: {url}")
    path, meta = download_video(url)
    print(f"Saved to: {path}")

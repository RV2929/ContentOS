"""
Step 1 — Download a YouTube video using yt-dlp.
Downloads the best available quality up to 1080p and saves it to DOWNLOADS_DIR.
"""

from __future__ import annotations

import base64
import os
import sys
import tempfile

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

    try:
        return _download_with_opts(url, _ydl_opts())
    except Exception as exc:
        message = str(exc).lower()
        if "requested format is not available" not in message and "no video formats" not in message:
            raise
        print("[downloader] Primary format unavailable — retrying with bestvideo+bestaudio/best")
        return _download_with_opts(url, _ydl_opts(FORMAT_FALLBACK))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python downloader.py <youtube_url>")
        sys.exit(1)

    url = sys.argv[1]
    print(f"Downloading: {url}")
    path, meta = download_video(url)
    print(f"Saved to: {path}")

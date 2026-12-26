"""
Step 1 — Download a YouTube video using yt-dlp.
Downloads the best available quality up to 1080p and saves it to DOWNLOADS_DIR.
"""

from __future__ import annotations

import base64
import os
import sys
import tempfile

import yt_dlp

from paths import downloads_dir, ffmpeg_bin

DOWNLOADS_DIR = str(downloads_dir())


def _cookies_file() -> str | None:
    raw = os.environ.get("YT_COOKIES_B64", "").strip()
    if not raw:
        path = os.environ.get("YT_COOKIES_FILE", "").strip()
        return path if path and os.path.isfile(path) else None
    data = base64.b64decode(raw)
    fd, path = tempfile.mkstemp(prefix="contentos_yt_cookies_", suffix=".txt")
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    return path


def _ydl_opts() -> dict:
    ffmpeg = ffmpeg_bin()
    ffmpeg_location = os.path.dirname(ffmpeg) if os.path.isfile(ffmpeg) else ffmpeg

    opts = {
        "format": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best",
        "merge_output_format": "mp4",
        "outtmpl": os.path.join(DOWNLOADS_DIR, "%(title)s.%(ext)s"),
        "ffmpeg_location": ffmpeg_location,
        "quiet": False,
        "no_warnings": False,
        "retries": 5,
        "fragment_retries": 5,
        "extractor_retries": 3,
    }

    proxy = os.environ.get("YT_PROXY", "").strip()
    if proxy:
        opts["proxy"] = proxy

    cookies = _cookies_file()
    if cookies:
        opts["cookiefile"] = cookies

    extractor_args = {}
    pot_url = os.environ.get("YT_POT_PROVIDER_URL", "").strip()
    # Default: enable the bgutil PO-token provider plugin when installed.
    if os.environ.get("YT_POT_PROVIDER", "1").strip() not in ("0", "false", "no"):
        if pot_url:
            extractor_args["youtubepot-bgutilhttp"] = {"base_url": [pot_url]}
        player_client = os.environ.get("YT_PLAYER_CLIENT", "mweb,tv,web_safari").strip()
        if player_client:
            extractor_args["youtube"] = {"player_client": player_client.split(",")}
    if extractor_args:
        opts["extractor_args"] = extractor_args

    return opts


def download_video(url: str) -> tuple[str, dict]:
    """Download a YouTube video. Returns (path to saved file, video metadata)."""
    os.makedirs(DOWNLOADS_DIR, exist_ok=True)

    with yt_dlp.YoutubeDL(_ydl_opts()) as ydl:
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


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python downloader.py <youtube_url>")
        sys.exit(1)

    url = sys.argv[1]
    print(f"Downloading: {url}")
    path, meta = download_video(url)
    print(f"Saved to: {path}")

#!/usr/bin/env python3
"""
Publish a ContentOS clip as an Instagram Reel via Meta's Instagram Graph API.

Flow:
  1. POST /{IG_USER_ID}/media  media_type=REELS, video_url=<public HTTPS URL>
  2. Poll GET /{container-id}?fields=status_code until FINISHED
  3. POST /{IG_USER_ID}/media_publish  creation_id=<container-id>

Requires IG_USER_ID, IG_ACCESS_TOKEN, and a public HTTPS VIDEO_BASE_URL.

Usage:
  python instagram_poster.py /path/to/clip.mp4 "Caption #hashtags"
  python instagram_poster.py --status

Output: JSON  {"ok": true, "updateId": "..."}
         or   {"ok": false, "error": "..."}
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import quote

import requests

ROOT = Path(__file__).resolve().parent
GRAPH_VERSION = os.environ.get("IG_GRAPH_VERSION", "v21.0")
GRAPH_HOST = os.environ.get("IG_GRAPH_HOST", "https://graph.facebook.com")

TRANSIENT_MARKERS = (
    "timeout",
    "timed out",
    "temporarily",
    "connection",
    "econnreset",
    "epipe",
    "enotfound",
    "503",
    "502",
    "429",
    "rate limit",
)


def _load_env() -> None:
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env()


def ig_user_id() -> str:
    return os.environ.get("IG_USER_ID", "").strip()


def ig_access_token() -> str:
    return os.environ.get("IG_ACCESS_TOKEN", "").strip()


def video_base_url() -> str:
    explicit = (os.environ.get("VIDEO_BASE_URL") or os.environ.get("PUBLIC_URL") or "").rstrip("/")
    if explicit:
        return explicit
    railway = os.environ.get("RAILWAY_PUBLIC_DOMAIN", "").strip()
    if railway:
        host = railway.replace("https://", "").replace("http://", "")
        return f"https://{host}"
    return ""


def graph_url(path: str) -> str:
    return f"{GRAPH_HOST.rstrip('/')}/{GRAPH_VERSION}/{path.lstrip('/')}"


def _is_transient(message: str, status: int | None = None) -> bool:
    blob = (message or "").lower()
    if status in (429, 500, 502, 503, 504):
        return True
    return any(marker in blob for marker in TRANSIENT_MARKERS)


def _request(method: str, url: str, *, params=None, data=None, timeout: int = 60, retries: int = 4):
    last_error = None
    for attempt in range(retries):
        try:
            resp = requests.request(method, url, params=params, data=data, timeout=timeout)
            try:
                body = resp.json()
            except Exception:
                body = {"error": {"message": resp.text[:400]}}
            if resp.ok and "error" not in body:
                return body
            err = body.get("error") or {}
            message = err.get("message") or resp.text[:400] or f"HTTP {resp.status_code}"
            if _is_transient(message, resp.status_code) and attempt < retries - 1:
                time.sleep(min(30, 2 ** attempt))
                continue
            raise RuntimeError(f"Instagram Graph API error ({resp.status_code}): {message}")
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_error = exc
            if attempt < retries - 1:
                time.sleep(min(30, 2 ** attempt))
                continue
            raise RuntimeError(f"Instagram network error: {exc}") from exc
    raise RuntimeError(f"Instagram request failed: {last_error}")


def public_video_url(video_path: Path) -> str:
    base = video_base_url()
    if not base:
        raise RuntimeError(
            "VIDEO_BASE_URL is not set. On Railway this is the service HTTPS domain, "
            "e.g. VIDEO_BASE_URL=https://contentos.up.railway.app"
        )
    if not base.startswith("https://"):
        raise RuntimeError(f"VIDEO_BASE_URL must be public HTTPS for Instagram to fetch the clip (got {base})")
    return f"{base}/clips/{quote(video_path.name)}"


def create_reels_container(video_url: str, caption: str) -> str:
    body = _request(
        "POST",
        graph_url(f"{ig_user_id()}/media"),
        data={
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption or "",
            "share_to_feed": "true",
            "access_token": ig_access_token(),
        },
        timeout=90,
    )
    container_id = body.get("id")
    if not container_id:
        raise RuntimeError(f"Instagram did not return a container id: {body}")
    return container_id


def wait_for_container(container_id: str, *, timeout_s: int = 300, interval_s: int = 5) -> None:
    deadline = time.time() + timeout_s
    last_status = None
    while time.time() < deadline:
        body = _request(
            "GET",
            graph_url(container_id),
            params={"fields": "status_code,status", "access_token": ig_access_token()},
            timeout=30,
        )
        last_status = (body.get("status_code") or "").upper()
        if last_status == "FINISHED":
            return
        if last_status in {"ERROR", "EXPIRED"}:
            detail = body.get("status") or last_status
            raise RuntimeError(f"Instagram container {container_id} {last_status}: {detail}")
        time.sleep(interval_s)
    raise RuntimeError(f"Instagram container {container_id} still {last_status or 'unknown'} after {timeout_s}s")


def publish_container(container_id: str) -> str:
    body = _request(
        "POST",
        graph_url(f"{ig_user_id()}/media_publish"),
        data={"creation_id": container_id, "access_token": ig_access_token()},
        timeout=60,
    )
    media_id = body.get("id")
    if not media_id:
        raise RuntimeError(f"Instagram publish did not return a media id: {body}")
    return media_id


def connection_status() -> dict:
    if not ig_user_id() or not ig_access_token():
        return {"platform": "instagram", "name": "Instagram", "connected": False, "error": "IG_USER_ID or IG_ACCESS_TOKEN not set"}
    try:
        body = _request(
            "GET",
            graph_url(ig_user_id()),
            params={"fields": "id,username", "access_token": ig_access_token()},
            timeout=20,
            retries=2,
        )
        return {
            "platform": "instagram",
            "name": body.get("username") or "Instagram",
            "connected": True,
            "id": body.get("id"),
        }
    except Exception as exc:
        return {"platform": "instagram", "name": "Instagram", "connected": False, "error": str(exc)}


def post_video(video_path: str, caption: str) -> dict:
    if not ig_user_id() or not ig_access_token():
        return {"ok": False, "error": "IG_USER_ID and IG_ACCESS_TOKEN must be set"}

    path = Path(video_path)
    if not path.exists():
        return {"ok": False, "error": f"File not found: {path}"}

    try:
        url = public_video_url(path)
        print(f"[instagram] Video URL: {url}", flush=True)
        container_id = create_reels_container(url, caption)
        print(f"[instagram] Container: {container_id}", flush=True)
        wait_for_container(container_id)
        media_id = publish_container(container_id)
        print(f"[instagram] Published: {media_id}", flush=True)
        return {"ok": True, "updateId": media_id, "containerId": container_id}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def build_caption(title: str) -> str:
    clean = " ".join(w for w in title.split() if not w.startswith("#"))
    return f"{clean}\n\n#Reels #Instagram #FYP #Viral"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Publish a clip as an Instagram Reel")
    parser.add_argument("--status", action="store_true", help="Print Instagram connection status")
    parser.add_argument("video", nargs="?", help="Path to MP4 file")
    parser.add_argument("caption", nargs="?", default="", help="Caption with hashtags")
    args = parser.parse_args()

    if args.status:
        print(json.dumps(connection_status()))
        sys.exit(0)

    if not args.video:
        parser.print_help()
        sys.exit(1)

    cap = args.caption or build_caption(Path(args.video).stem.replace("_", " "))
    result = post_video(args.video, cap)
    print(json.dumps(result))
    sys.exit(0 if result.get("ok") else 1)

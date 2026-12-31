#!/usr/bin/env python3
"""
Publish one ContentOS TikTok clip through Zernio's free-tier API.

The destination is locked to @yteditsss_. Every publish first reads the
connected account and refuses to continue if the handle, platform, or
account id does not match.

Usage:
  python zernio_poster.py /path/to/clip.mp4 "Caption"
  python zernio_poster.py --verify

Output: JSON {"ok": true, "postId": "..."} or {"ok": false, "error": "..."}
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path

import requests

from tiktok_logic import (
    configured_tiktok_handle,
    destination_matches,
    tiktok_publish_enabled,
)

ROOT = Path(__file__).resolve().parent
API_BASE = os.environ.get("ZERNIO_API_BASE", "https://api.zernio.com/v2").rstrip("/")
POLL_SECONDS = 4
POLL_ATTEMPTS = 45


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


class ZernioError(RuntimeError):
    pass


def api_key() -> str:
    return os.environ.get("ZERNIO_API_KEY", "").strip()


def configured_account_id() -> str:
    return os.environ.get("ZERNIO_TIKTOK_ACCOUNT_ID", "").strip()


def _headers(idempotency: str | None = None) -> dict:
    key = api_key()
    if not key:
        raise ZernioError("ZERNIO_API_KEY is not set")
    headers = {
        "Authorization": f"Bearer {key}",
        "Accept": "application/json",
    }
    if idempotency:
        headers["Idempotency-Key"] = idempotency
    return headers


def _request(method: str, url: str, **kwargs):
    timeout = kwargs.pop("timeout", 60)
    response = requests.request(method, url, timeout=timeout, **kwargs)
    return response


def _json(response) -> dict:
    try:
        payload = response.json()
    except Exception as exc:
        raise ZernioError(f"Zernio returned non-JSON ({response.status_code})") from exc
    if response.status_code >= 400:
        err = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(err, dict):
            message = err.get("message") or err.get("code") or str(err)
        else:
            message = payload.get("message") if isinstance(payload, dict) else response.text
        raise ZernioError(f"Zernio {response.status_code}: {message}")
    return payload if isinstance(payload, dict) else {"data": payload}


def list_tiktok_accounts(request=_request) -> list[dict]:
    handle = configured_tiktok_handle()
    response = request(
        "GET",
        f"{API_BASE}/accounts",
        headers=_headers(),
        params={"platform": "tiktok", "search": handle, "status": "connected", "limit": 50},
    )
    payload = _json(response)
    rows = payload.get("data") or payload.get("accounts") or []
    return [row for row in rows if isinstance(row, dict)]


def get_account(account_id: str, request=_request) -> dict:
    response = request("GET", f"{API_BASE}/accounts/{account_id}", headers=_headers())
    payload = _json(response)
    if "data" in payload and isinstance(payload["data"], dict) and payload["data"].get("id"):
        return payload["data"]
    return payload


def resolve_locked_account(request=_request) -> dict:
    expected_id = configured_account_id()
    expected_handle = configured_tiktok_handle()
    if expected_id:
        account = get_account(expected_id, request=request)
    else:
        matches = []
        for row in list_tiktok_accounts(request=request):
            ok, _ = destination_matches(row, expected_handle=expected_handle)
            if ok:
                matches.append(row)
        if len(matches) != 1:
            raise ZernioError(
                f"expected exactly one connected TikTok account @{expected_handle}, found {len(matches)}"
            )
        account = get_account(matches[0]["id"], request=request) if matches[0].get("id") else matches[0]

    ok, reason = destination_matches(
        account,
        expected_handle=expected_handle,
        expected_account_id=expected_id or None,
    )
    if not ok:
        raise ZernioError(f"destination check failed: {reason}")
    return account


def publishing_limits(account_id: str, request=_request) -> dict:
    response = request(
        "GET",
        f"{API_BASE}/accounts/{account_id}/publishing-limits",
        headers=_headers(),
    )
    return _json(response)


def upload_media(file_path: str, request=_request) -> str:
    path = Path(file_path)
    size = path.stat().st_size
    start = request(
        "POST",
        f"{API_BASE}/media/uploads",
        headers={**_headers(str(uuid.uuid4())), "Content-Type": "application/json"},
        json={"filename": path.name, "contentType": "video/mp4", "size": size},
    )
    payload = _json(start)
    upload_id = payload.get("id")
    upload_url = payload.get("uploadUrl")
    public_url = payload.get("url")
    if payload.get("status") == "completed" and public_url:
        return public_url
    if not upload_id or not upload_url:
        raise ZernioError("media upload did not return uploadUrl")

    with path.open("rb") as handle:
        put = request(
            "PUT",
            upload_url,
            data=handle,
            headers={"Content-Type": "video/mp4"},
            timeout=180,
        )
    if put.status_code >= 400:
        raise ZernioError(f"media PUT failed ({put.status_code})")

    complete = request(
        "POST",
        f"{API_BASE}/media/uploads/{upload_id}/complete",
        headers=_headers(),
    )
    done = _json(complete)
    url = done.get("url") or public_url
    if not url:
        raise ZernioError("media complete did not return a public url")
    return url


def _privacy_level(limits: dict) -> str:
    levels = limits.get("privacyLevels") or []
    values = [row.get("value") for row in levels if isinstance(row, dict)]
    if "PUBLIC_TO_EVERYONE" in values or not values:
        return "PUBLIC_TO_EVERYONE"
    return values[0]


def create_tiktok_post(account_id: str, media_url: str, caption: str, privacy: str, request=_request) -> dict:
    body = {
        "content": caption[:2200],
        "mediaItems": [{"type": "video", "url": media_url}],
        "platforms": [
            {
                "platform": "tiktok",
                "accountId": account_id,
                "platformOptions": {
                    "privacyLevel": privacy,
                    "allowComment": True,
                    "allowDuet": True,
                    "allowStitch": True,
                    "contentPreviewConfirmed": True,
                    "expressConsentGiven": True,
                },
            }
        ],
        "publishNow": True,
    }
    response = request(
        "POST",
        f"{API_BASE}/posts",
        headers={**_headers(str(uuid.uuid4())), "Content-Type": "application/json"},
        json=body,
    )
    return _json(response)


def wait_for_publish(post_id: str, request=_request) -> dict:
    last = {}
    for _ in range(POLL_ATTEMPTS):
        response = request("GET", f"{API_BASE}/posts/{post_id}", headers=_headers())
        last = _json(response)
        if "data" in last and isinstance(last["data"], dict) and last["data"].get("id"):
            last = last["data"]
        platforms = last.get("platforms") or last.get("destinations") or []
        leg = platforms[0] if platforms else last
        status = str(leg.get("status") or last.get("status") or "").lower()
        if status == "published":
            if leg.get("publicPostUnconfirmed"):
                time.sleep(POLL_SECONDS)
                continue
            return last
        if status in ("failed", "cancelled"):
            raise ZernioError(leg.get("error") or last.get("error") or f"post {status}")
        time.sleep(POLL_SECONDS)
    raise ZernioError("timed out waiting for TikTok publication")


def verify_destination(request=_request) -> dict:
    account = resolve_locked_account(request=request)
    limits = publishing_limits(account["id"], request=request)
    if limits.get("canPostMore") is False:
        raise ZernioError("TikTok account cannot post more right now")
    return {"account": account, "limits": limits}


def publish_clip(file_path: str, caption: str, request=_request) -> dict:
    if not tiktok_publish_enabled():
        raise ZernioError("TIKTOK_PUBLISH_ENABLED is off — refusing to publish")
    if not os.path.isfile(file_path):
        raise ZernioError(f"clip not found: {file_path}")

    verified = verify_destination(request=request)
    account = verified["account"]
    # Re-read immediately before upload so a swapped connection cannot slip through.
    account = resolve_locked_account(request=request)
    media_url = upload_media(file_path, request=request)
    privacy = _privacy_level(verified["limits"])
    created = create_tiktok_post(account["id"], media_url, caption, privacy, request=request)
    post_id = created.get("id")
    if not post_id:
        raise ZernioError("Zernio did not return a post id")
    published = wait_for_publish(post_id, request=request)
    return {
        "ok": True,
        "postId": post_id,
        "accountId": account["id"],
        "username": account.get("username"),
        "post": published,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("clip", nargs="?")
    parser.add_argument("caption", nargs="?", default="")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args(argv)

    try:
        if args.verify:
            result = verify_destination()
            print(json.dumps({"ok": True, "accountId": result["account"]["id"], "username": result["account"].get("username")}))
            return 0
        if not args.clip:
            raise ZernioError("clip path required")
        result = publish_clip(args.clip, args.caption or "")
        print(json.dumps({"ok": True, "postId": result["postId"], "accountId": result["accountId"]}))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1


if __name__ == "__main__":
    sys.exit(main())

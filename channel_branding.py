"""Per-channel YouTube handles, watermarks, and follow lines."""

from __future__ import annotations

from scheduler_queue import normalize_channel

CHANNEL_BRANDING = {
    "podcast": {
        "display_name": "Clipperz29",
        "handle": "@Clipperz29",
        "follow_line": "Follow @Clipperz29 for daily clips",
        "instagram_handle": "@clipperz29_",
        "instagram_follow_line": "Follow @clipperz29_ for daily clips",
    },
    "minddecoded": {
        "display_name": "MindDecoded29",
        "handle": "@MindDecoded29x",
        "follow_line": "Follow @MindDecoded29x for daily clips",
        "instagram_handle": "@MindDecoded29x",
        "instagram_follow_line": "Follow @MindDecoded29x for daily clips",
    },
    "founders": {
        "display_name": "Founders29x",
        "handle": "@Founders29x",
        "follow_line": "Follow @Founders29x for daily clips",
        "instagram_handle": "@Founders29x",
        "instagram_follow_line": "Follow @Founders29x for daily clips",
    },
}

YOUTUBE_CHANNELS = ("podcast", "minddecoded", "founders")


def branding_for(channel: str | None) -> dict[str, str]:
    key = normalize_channel(channel)
    if key == "tiktok":
        return {
            "display_name": "@yteditsss_",
            "handle": "",
            "follow_line": "",
            "instagram_handle": "",
            "instagram_follow_line": "",
        }
    return dict(CHANNEL_BRANDING.get(key) or CHANNEL_BRANDING["podcast"])


def watermark_text_for(channel: str | None) -> str:
    return branding_for(channel).get("handle") or ""


def follow_line_for(channel: str | None) -> str:
    return branding_for(channel).get("follow_line") or ""


def instagram_follow_line_for(channel: str | None) -> str:
    return branding_for(channel).get("instagram_follow_line") or ""


def display_name_for(channel: str | None) -> str:
    return branding_for(channel).get("display_name") or "Clipperz29"

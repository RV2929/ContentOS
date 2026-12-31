"""
Pure helpers for the @yteditsss_ TikTok channel.

Kept free of network and ffmpeg so unit tests can lock routing, warmup,
disk budgets, moment picking, and destination checks.
"""

from __future__ import annotations

import datetime
import os
import re
import zoneinfo

TIKTOK_CHANNEL = "tiktok"
TIKTOK_ALIASES = ("tiktok", "yteditsss", "yteditsss_", "speed")
TIKTOK_HANDLE = "yteditsss_"
LONDON = zoneinfo.ZoneInfo("Europe/London")

CLIP_MIN_SECONDS = 15.0
CLIP_MAX_SECONDS = 35.0
MAX_FINISHED_CLIPS = 10
PEAK_BUDGET_BYTES = 230 * 1024 * 1024
HARD_FREE_FLOOR_BYTES = 256 * 1024 * 1024
SECTION_PAD_SECONDS = 1.5
MAX_SECTION_DOWNLOAD_SECONDS = 45.0

# Official IShowSpeed YouTube channels. Discovery refuses any other channel id.
SPEED_CHANNELS = (
    {
        "handle": "IShowSpeed",
        "channel_id": "UCWsDFcIhY2DBi3GB5uykGXA",
        "title": "IShowSpeed",
    },
    {
        "handle": "LiveSpeedy",
        "channel_id": "UC2bW_AY9BlbYLGJSXAbjS4Q",
        "title": "Live Speedy",
    },
    {
        "handle": "speedyboykins7869",
        "channel_id": "UCd09ztChTkJ9dlY6RLawSog",
        "title": "Speedy Boykins",
    },
)
SPEED_CHANNEL_IDS = {row["channel_id"] for row in SPEED_CHANNELS}

PLAYFUL_EMOJIS = ("😭", "🤣", "💀", "😳", "🔥")
EXAMPLE_TITLE_STEMS = (
    "who gave bro these ideas",
    "djkhalid back at it again",
    "speed was not ready",
    "bro really tried that",
    "this went left quick",
    "no way he said that",
    "chat is never beating this",
    "he doubled down immediately",
)


def env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def tiktok_channel_enabled() -> bool:
    return env_flag("TIKTOK_CHANNEL_ENABLED", False)


def tiktok_publish_enabled() -> bool:
    return env_flag("TIKTOK_PUBLISH_ENABLED", False)


def is_tiktok_channel(channel: str | None) -> bool:
    if not channel:
        return False
    return str(channel).strip().lower() in TIKTOK_ALIASES


def normalize_tiktok_handle(value: str | None) -> str:
    text = (value or "").strip().lstrip("@").lower()
    return text


def configured_tiktok_handle() -> str:
    return normalize_tiktok_handle(os.environ.get("TIKTOK_HANDLE") or TIKTOK_HANDLE)


def london_now(now: datetime.datetime | None = None) -> datetime.datetime:
    if now is None:
        return datetime.datetime.now(LONDON)
    if now.tzinfo is None:
        return now.replace(tzinfo=LONDON)
    return now.astimezone(LONDON)


def warmup_day_number(started_at: datetime.datetime | str, now: datetime.datetime | None = None) -> int:
    """1-based day index in Europe/London, counting the start date as day 1."""
    start = started_at
    if isinstance(start, str):
        start = datetime.datetime.fromisoformat(start)
    start_day = london_now(start).date()
    today = london_now(now).date()
    delta = (today - start_day).days + 1
    return max(1, delta)


def daily_cap_for_warmup_day(day_number: int) -> int:
    day = max(1, int(day_number))
    if day <= 3:
        return 3
    if day <= 7:
        return 4
    if day <= 10:
        return 6
    if day <= 14:
        return 8
    return 10


def min_spacing_seconds(daily_cap: int) -> int:
    cap = max(1, int(daily_cap))
    # Spread across a 16-hour London daytime window (08:00–00:00).
    return int((16 * 3600) / cap)


def london_slot_datetimes(day: datetime.date, daily_cap: int) -> list[datetime.datetime]:
    cap = max(1, int(daily_cap))
    window_start = datetime.datetime(day.year, day.month, day.day, 8, 0, tzinfo=LONDON)
    window_minutes = 16 * 60
    slots = []
    for idx in range(cap):
        offset = int(idx * window_minutes / cap)
        slots.append(window_start + datetime.timedelta(minutes=offset))
    return slots


def next_tiktok_slot(
    schedule: dict,
    *,
    started_at: datetime.datetime | str,
    now: datetime.datetime | None = None,
    ignore_filenames: set[str] | None = None,
) -> datetime.datetime:
    """
    Next Europe/London slot that respects the warmup cap.

    Missed slots are skipped. The returned time is never in the past, so a
    backlog cannot collapse into a burst.
    """
    now_london = london_now(now)
    ignore = ignore_filenames or set()
    day_number = warmup_day_number(started_at, now_london)
    cap = daily_cap_for_warmup_day(day_number)

    occupied: dict[datetime.date, int] = {}
    latest_today: datetime.datetime | None = None
    for filename, entry in (schedule or {}).items():
        if filename in ignore:
            continue
        if not is_tiktok_channel(entry.get("channel")):
            continue
        if entry.get("status") not in ("pending", "uploading", "done"):
            continue
        stamp = entry.get("scheduledAt") or entry.get("tiktokDoneAt")
        if not stamp:
            continue
        at = london_now(datetime.datetime.fromisoformat(stamp))
        occupied[at.date()] = occupied.get(at.date(), 0) + 1
        if at.date() == now_london.date() and (latest_today is None or at > latest_today):
            latest_today = at

    day = now_london.date()
    spacing = datetime.timedelta(seconds=min_spacing_seconds(cap))
    for _ in range(21):
        day_cap = daily_cap_for_warmup_day(warmup_day_number(started_at, datetime.datetime(day.year, day.month, day.day, 12, tzinfo=LONDON)))
        used = occupied.get(day, 0)
        if used < day_cap:
            for slot in london_slot_datetimes(day, day_cap):
                if slot <= now_london:
                    continue
                if latest_today and day == now_london.date() and slot < latest_today + spacing:
                    continue
                return slot.astimezone(datetime.timezone.utc)
        day += datetime.timedelta(days=1)
        latest_today = None
        cap = daily_cap_for_warmup_day(warmup_day_number(started_at, datetime.datetime(day.year, day.month, day.day, 12, tzinfo=LONDON)))
        spacing = datetime.timedelta(seconds=min_spacing_seconds(cap))

    fallback = now_london + datetime.timedelta(hours=2)
    return fallback.astimezone(datetime.timezone.utc)


def can_publish_tiktok_now(
    schedule: dict,
    *,
    started_at: datetime.datetime | str,
    now: datetime.datetime | None = None,
) -> tuple[bool, str]:
    """One post at a time, warmup cap, and no catch-up bursts."""
    now_london = london_now(now)
    day_number = warmup_day_number(started_at, now_london)
    cap = daily_cap_for_warmup_day(day_number)
    posted_today = 0
    last_done: datetime.datetime | None = None
    uploading = False
    for entry in (schedule or {}).values():
        if not is_tiktok_channel(entry.get("channel")):
            continue
        if entry.get("status") == "uploading":
            uploading = True
        stamp = entry.get("tiktokDoneAt")
        if entry.get("status") == "done" and stamp:
            at = london_now(datetime.datetime.fromisoformat(stamp))
            if at.date() == now_london.date():
                posted_today += 1
            if last_done is None or at > last_done:
                last_done = at
    if uploading:
        return False, "a TikTok publish is already in flight"
    if posted_today >= cap:
        return False, f"warmup cap reached ({posted_today}/{cap})"
    if last_done is not None:
        wait = min_spacing_seconds(cap)
        elapsed = (now_london - last_done).total_seconds()
        if elapsed < wait:
            return False, "waiting for the next London slot"
    return True, "ok"


def tiktok_disk_usage_bytes(paths: list[str]) -> int:
    total = 0
    for path in paths:
        try:
            if os.path.isfile(path):
                total += os.path.getsize(path)
        except OSError:
            continue
    return total


def can_start_tiktok_work(
    *,
    free_bytes: int,
    tiktok_bytes: int,
    finished_unposted: int,
    working_bytes: int = 80 * 1024 * 1024,
    peak_budget: int = PEAK_BUDGET_BYTES,
    hard_floor: int = HARD_FREE_FLOOR_BYTES,
    max_finished: int = MAX_FINISHED_CLIPS,
) -> tuple[bool, str]:
    if finished_unposted >= max_finished:
        return False, f"already holding {finished_unposted} unposted TikTok clips"
    if tiktok_bytes + working_bytes > peak_budget:
        return False, "TikTok peak disk budget would be exceeded"
    if free_bytes < hard_floor + working_bytes:
        return False, "free disk is below the TikTok safety floor"
    if free_bytes - working_bytes < hard_floor:
        return False, "TikTok work would drop free disk under the safety floor"
    return True, "ok"


def is_speed_channel_id(channel_id: str | None) -> bool:
    return bool(channel_id) and channel_id in SPEED_CHANNEL_IDS


def video_is_finished(info: dict) -> bool:
    live = (info.get("live_status") or "").lower()
    if live in ("is_live", "is_upcoming", "post_live"):
        return False
    if info.get("is_live") or info.get("was_live") is False and live == "is_live":
        return False
    duration = info.get("duration")
    if duration is not None and float(duration) < CLIP_MIN_SECONDS:
        return False
    return True


def _clamp_window(start: float, end: float, duration: float) -> tuple[float, float] | None:
    start = max(0.0, start)
    end = min(duration, end)
    if end - start < CLIP_MIN_SECONDS:
        end = min(duration, start + CLIP_MIN_SECONDS)
        start = max(0.0, end - CLIP_MIN_SECONDS)
    if end - start > CLIP_MAX_SECONDS:
        mid = (start + end) / 2
        start = max(0.0, mid - CLIP_MAX_SECONDS / 2)
        end = min(duration, start + CLIP_MAX_SECONDS)
        start = max(0.0, end - CLIP_MAX_SECONDS)
    if end - start < CLIP_MIN_SECONDS or end <= start:
        return None
    return (round(start, 2), round(end, 2))


def _overlaps(a: tuple[float, float], b: tuple[float, float], gap: float = 8.0) -> bool:
    return not (a[1] + gap <= b[0] or b[1] + gap <= a[0])


def pick_moments(
    *,
    duration: float,
    heatmap: list[dict] | None = None,
    chapters: list[dict] | None = None,
    captions: list[dict] | None = None,
    limit: int = 3,
) -> list[dict]:
    """
    Choose 15–35s windows from metadata only.

    Preference: most-replayed heatmap peaks, then chapters, then caption
    punchlines. Never returns a window that would require the full stream.
    """
    duration = float(duration or 0)
    if duration < CLIP_MIN_SECONDS:
        return []

    scored: list[tuple[float, float, float, str]] = []

    for point in heatmap or []:
        try:
            start = float(point.get("start_time", point.get("start", 0)))
            end = float(point.get("end_time", point.get("end", start)))
            value = float(point.get("value", 0))
        except (TypeError, ValueError):
            continue
        center = (start + end) / 2 if end > start else start
        window = _clamp_window(center - 12, center + 12, duration)
        if window:
            scored.append((value + 3.0, window[0], window[1], "heatmap"))

    for chapter in chapters or []:
        try:
            start = float(chapter.get("start_time", chapter.get("start", 0)))
            end = float(chapter.get("end_time", chapter.get("end", start + CLIP_MAX_SECONDS)))
        except (TypeError, ValueError):
            continue
        window = _clamp_window(start, min(end, start + 28), duration)
        if window:
            scored.append((1.6, window[0], window[1], "chapter"))

    punch = re.compile(r"\b(oh my god|no way|what|bro|speed|scream|laugh|wait)\b", re.I)
    for cue in captions or []:
        text = str(cue.get("text") or "")
        if not punch.search(text):
            continue
        try:
            start = float(cue.get("start", 0))
        except (TypeError, ValueError):
            continue
        window = _clamp_window(start - 4, start + 22, duration)
        if window:
            scored.append((1.2, window[0], window[1], "caption"))

    if not scored:
        # Captions may be missing after a 429. Heatmap/chapters already ran;
        # fall back to spaced windows, still never the whole VOD.
        span = min(CLIP_MAX_SECONDS, max(CLIP_MIN_SECONDS, 24.0))
        if duration <= 90:
            starts = [0.0]
        else:
            starts = [duration * 0.25, duration * 0.5, duration * 0.75]
        for start in starts:
            window = _clamp_window(start, start + span, duration)
            if window:
                scored.append((0.4, window[0], window[1], "spaced"))

    scored.sort(key=lambda row: row[0], reverse=True)
    chosen: list[dict] = []
    for score, start, end, reason in scored:
        window = (start, end)
        if any(_overlaps(window, (item["start"], item["end"])) for item in chosen):
            continue
        chosen.append({"start": start, "end": end, "reason": reason, "score": score})
        if len(chosen) >= max(1, limit):
            break
    return chosen


def section_download_bounds(start: float, end: float, duration: float | None = None) -> tuple[float, float]:
    pad_start = max(0.0, float(start) - SECTION_PAD_SECONDS)
    pad_end = float(end) + SECTION_PAD_SECONDS
    if duration:
        pad_end = min(float(duration), pad_end)
    if pad_end - pad_start > MAX_SECTION_DOWNLOAD_SECONDS:
        pad_end = pad_start + MAX_SECTION_DOWNLOAD_SECONDS
    return (round(pad_start, 2), round(pad_end, 2))


def _clean_title_source(text: str) -> str:
    cleaned = re.sub(r"https?://\S+", " ", text or "")
    cleaned = re.sub(r"[#@]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_|")
    return cleaned


def _title_stem(text: str) -> str:
    words = re.findall(r"[A-Za-z0-9']+", _clean_title_source(text))
    filler = {"the", "a", "an", "and", "or", "to", "of", "in", "on", "for", "with"}
    kept = [word for word in words if word.lower() not in filler] or words
    snippet = " ".join(kept[:7]).strip()
    if not snippet:
        return ""
    return snippet[0].upper() + snippet[1:]


def _is_example_title(text: str) -> bool:
    stem = re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()
    return any(example in stem for example in EXAMPLE_TITLE_STEMS)


def speech_word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9']+", text or ""))


def window_caption_text(cues: list[dict] | None, start: float, end: float) -> str:
    parts = []
    for cue in cues or []:
        try:
            cue_start = float(cue.get("start", 0))
            cue_end = float(cue.get("end", cue_start))
        except (TypeError, ValueError):
            continue
        if cue_end <= start or cue_start >= end:
            continue
        text = str(cue.get("text") or "").strip()
        if text:
            parts.append(text)
    return " ".join(parts).strip()


def section_is_weak(text: str) -> bool:
    words = speech_word_count(text)
    compact = re.sub(r"[^A-Za-z0-9']+", "", text or "")
    return words < 4 or len(compact) < 12


def moment_is_visually_strong(moment: dict | None) -> bool:
    if not moment:
        return False
    if moment.get("reason") == "heatmap" and float(moment.get("score") or 0) >= 3.4:
        return True
    return False


def chapter_title_for_window(chapters: list[dict] | None, start: float, end: float) -> str:
    mid = (float(start) + float(end)) / 2
    for chapter in chapters or []:
        try:
            chapter_start = float(chapter.get("start_time", chapter.get("start", 0)))
            chapter_end = float(chapter.get("end_time", chapter.get("end", chapter_start)))
        except (TypeError, ValueError):
            continue
        if chapter_start <= mid <= chapter_end:
            return str(chapter.get("title") or "").strip()
    return ""


def playful_title(
    caption_text: str = "",
    index: int = 0,
    *,
    video_title: str = "",
    chapter_title: str = "",
    used: set[str] | None = None,
) -> str:
    """Build a per-clip title from that clip's speech, chapter, or source title."""
    emoji_a = PLAYFUL_EMOJIS[index % len(PLAYFUL_EMOJIS)]
    emoji_b = PLAYFUL_EMOJIS[(index + 1) % len(PLAYFUL_EMOJIS)]
    used_stems = {re.sub(r"[^a-z0-9]+", " ", item.lower()).strip() for item in (used or set())}

    sources = []
    if caption_text and not section_is_weak(caption_text):
        sources.append(caption_text)
    sources.extend([chapter_title, video_title])
    for source in sources:
        stem = _title_stem(source)
        if not stem or _is_example_title(stem):
            continue
        key = re.sub(r"[^a-z0-9]+", " ", stem.lower()).strip()
        if key in used_stems:
            continue
        if index % 2 == 0:
            return f"{stem} {emoji_a}"
        return f"{stem} {emoji_a}{emoji_b}"

    fallback = _title_stem(video_title) or "Speed clip"
    if index % 2 == 0:
        return f"{fallback} {emoji_a}"
    return f"{fallback} {emoji_a}{emoji_b}"


def tiktok_caption(title: str) -> str:
    clean = re.sub(r"\s+", " ", (title or "").strip())
    return (
        f"{clean}\n\n"
        "Credit: IShowSpeed\n"
        "#IShowSpeed #Speed #fyp"
    )


def destination_matches(
    account: dict | None,
    *,
    expected_handle: str | None = None,
    expected_account_id: str | None = None,
) -> tuple[bool, str]:
    """Fail closed unless the Zernio account is the configured TikTok handle."""
    if not account or not isinstance(account, dict):
        return False, "Zernio account lookup returned nothing"
    platform = str(account.get("platform") or "").lower()
    if platform != "tiktok":
        return False, f"account platform is {platform or 'missing'}, not tiktok"
    handle = normalize_tiktok_handle(account.get("username") or account.get("displayName"))
    wanted = normalize_tiktok_handle(expected_handle or configured_tiktok_handle())
    if handle != wanted:
        return False, f"account handle @{handle or 'unknown'} does not match @{wanted}"
    account_id = str(account.get("id") or "")
    if expected_account_id and account_id != expected_account_id:
        return False, "account id does not match ZERNIO_TIKTOK_ACCOUNT_ID"
    status = str(account.get("status") or "").lower()
    if status and status != "connected":
        return False, f"account status is {status}"
    if account.get("needsReconnection"):
        return False, "account needs reconnection"
    if account.get("isEnabled") is False:
        return False, "account is not enabled for posting"
    return True, "ok"

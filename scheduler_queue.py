"""
Per-channel daily posting queue.

Caps each channel (podcast, minddecoded, founders) at the configured YouTube
upload cap (default 10, matching YouTube's typical per-channel daily limit)
and DAILY_CAP_IG Instagram/Buffer posts per calendar day (system local time),
spread evenly across the full 24 hours. When a day fills up, overflow rolls to
the next day, then the next, etc. — first-in-first-out across whatever order
filenames are handed in.

Used by contentos.py to slot newly generated clips, and by reslot_backlog.py
to re-spread any already-pending entries in schedule.json.
"""

import datetime
import os
import zoneinfo


def _positive_int_env(*names: str, default: int) -> int:
    for name in names:
        raw = os.environ.get(name, "").strip()
        if not raw:
            continue
        try:
            value = int(raw)
        except ValueError:
            continue
        if value > 0:
            return value
    return default


def daily_cap_yt(channel: str | None = None) -> int:
    """YouTube uploads per channel per day. Default 10; override with env.

    Per-channel vars win: YT_DAILY_CAP_PODCAST, YT_DAILY_CAP_MINDDECODED,
    YT_DAILY_CAP_FOUNDERS. Otherwise YT_DAILY_CAP / DAILY_UPLOAD_CAP / DAILY_CAP_YT.
    """
    if channel:
        key = normalize_channel(channel).upper()
        per_channel = _positive_int_env(f"YT_DAILY_CAP_{key}", default=0)
        if per_channel:
            return per_channel
    return _positive_int_env("YT_DAILY_CAP", "DAILY_UPLOAD_CAP", "DAILY_CAP_YT", default=10)


DAILY_CAP_YT = daily_cap_yt()   # YouTube uploads per channel per day (144-min spacing at 10)
DAILY_CAP_IG = 20   # Instagram/Buffer posts per channel per day (72-min spacing)
DAILY_CAP = DAILY_CAP_YT  # default used by allocate_slots() and reslot_backlog.py

# Statuses that occupy a slot on their scheduled day (already posted, actively
# posting, or waiting to post). "failed" clips never posted, so they don't
# consume a day's cap.
ACTIVE_STATUSES = ("pending", "uploading", "done")


def normalize_channel(channel: str | None) -> str:
    """Mirror dashboard/lib/schedulerLogic.js normalizeChannel().

    Canonical keys are podcast / minddecoded / founders / tiktok. Legacy
    football and streamers aliases still map onto MindDecoded29 and Founders29x.
    TikTok aliases stay on the TikTok channel and never fall back to podcast.
    """
    if channel in ("minddecoded", "football"):
        return "minddecoded"
    if channel in ("founders", "streamers"):
        return "founders"
    if channel in ("tiktok", "yteditsss", "yteditsss_", "speed"):
        return "tiktok"
    return "podcast"


def _local_zone() -> datetime.tzinfo:
    try:
        link = os.readlink("/etc/localtime")
        name = link.split("zoneinfo/")[-1]
        return zoneinfo.ZoneInfo(name)
    except OSError:
        return datetime.datetime.now().astimezone().tzinfo


def _slot_datetime(
    day: datetime.date, slot_index: int, tz: datetime.tzinfo, cap: int | None = None,
) -> datetime.datetime:
    """The local datetime for the Nth (0-based) posting slot of a given day,
    evenly spaced across the full 24 hours."""
    cap = max(cap if cap is not None else daily_cap_yt(), 1)
    total_minutes = int(slot_index * (24 * 60) / cap)
    hour, minute = divmod(total_minutes, 60)
    return datetime.datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)


def allocate_slots(
    schedule: dict,
    channel: str,
    filenames: list[str],
    now: datetime.datetime | None = None,
) -> dict[str, datetime.datetime]:
    """
    Assign each filename in `filenames` (already in FIFO order) the next
    available posting slot for `channel`, respecting DAILY_CAP/day. Existing
    schedule entries for this channel (excluding the filenames being
    (re)assigned) count against each day's cap.

    Returns {filename: scheduled_at_utc_datetime}.
    """
    tz = _local_zone()
    now = (now or datetime.datetime.now(tz)).astimezone(tz)
    channel = normalize_channel(channel)
    reassigning = set(filenames)
    cap = daily_cap_yt(channel)

    # How many posts are already committed to each day for this channel,
    # from entries we are NOT re-slotting right now.
    fixed_counts: dict[datetime.date, int] = {}
    for fname, entry in schedule.items():
        if fname in reassigning:
            continue
        if normalize_channel(entry.get("channel")) != channel:
            continue
        if entry.get("status") not in ACTIVE_STATUSES:
            continue
        scheduled_at = entry.get("scheduledAt")
        if not scheduled_at:
            # No timestamp to attribute to a day — e.g. a stuck clip that was
            # manually cleared for reslotting, or legacy data predating this
            # field. It isn't part of `filenames` (this call's reassignment
            # batch), so we can't give it a fresh slot here either; just
            # don't count it against any day's cap instead of crashing.
            continue
        at = datetime.datetime.fromisoformat(scheduled_at).astimezone(tz)
        day = at.date()
        fixed_counts[day] = fixed_counts.get(day, 0) + 1

    assigned_counts: dict[datetime.date, int] = {}   # real assignments made in this call
    claimed_slot_idx: dict[datetime.date, set] = {}  # grid positions used or burned (past)

    result: dict[str, datetime.datetime] = {}
    day = now.date()

    for fname in filenames:
        while True:
            real_used = fixed_counts.get(day, 0) + assigned_counts.get(day, 0)
            if real_used >= cap:
                day += datetime.timedelta(days=1)
                continue

            claimed = claimed_slot_idx.setdefault(day, set())
            chosen_idx = None
            chosen_dt = None
            for idx in range(cap):
                if idx in claimed:
                    continue
                candidate = _slot_datetime(day, idx, tz, cap)
                if day == now.date() and candidate <= now:
                    claimed.add(idx)  # slot time already elapsed today — unusable
                    continue
                chosen_idx = idx
                chosen_dt = candidate
                break

            if chosen_idx is None:
                # All of today's remaining slot times have already elapsed.
                day += datetime.timedelta(days=1)
                continue

            claimed.add(chosen_idx)
            assigned_counts[day] = assigned_counts.get(day, 0) + 1
            result[fname] = chosen_dt.astimezone(datetime.timezone.utc)
            break

    return result

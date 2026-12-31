import datetime

from tiktok_speed import face_crop_filter, render_title_banner
from tiktok_logic import (
    can_publish_tiktok_now,
    can_start_tiktok_work,
    daily_cap_for_warmup_day,
    destination_matches,
    is_speed_channel_id,
    is_tiktok_channel,
    moment_is_visually_strong,
    next_tiktok_slot,
    pick_moments,
    playful_title,
    section_download_bounds,
    section_is_weak,
    tiktok_caption,
    warmup_day_number,
)
from scheduler_queue import normalize_channel
from clipper import clips_dir_for


def test_tiktok_aliases_do_not_fall_back_to_podcast():
    assert normalize_channel("tiktok") == "tiktok"
    assert normalize_channel("yteditsss_") == "tiktok"
    assert normalize_channel("speed") == "tiktok"
    assert normalize_channel("unknown") == "podcast"
    assert is_tiktok_channel("tiktok")
    assert clips_dir_for("tiktok").endswith("/tiktok")
    assert clips_dir_for("podcast").endswith("/podcast")


def test_warmup_caps():
    assert daily_cap_for_warmup_day(1) == 3
    assert daily_cap_for_warmup_day(3) == 3
    assert daily_cap_for_warmup_day(4) == 4
    assert daily_cap_for_warmup_day(8) == 6
    assert daily_cap_for_warmup_day(11) == 8
    assert daily_cap_for_warmup_day(15) == 10


def test_warmup_day_counts_london_dates():
    start = datetime.datetime(2026, 12, 1, 23, 30, tzinfo=datetime.timezone.utc)
    now = datetime.datetime(2026, 12, 2, 1, 0, tzinfo=datetime.timezone.utc)
    assert warmup_day_number(start, now) >= 1


def test_next_slot_skips_past_times_and_respects_cap():
    start = "2026-12-01T08:00:00+00:00"
    now = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=datetime.timezone.utc)
    schedule = {
        "a.mp4": {"channel": "tiktok", "status": "pending", "scheduledAt": "2026-12-01T08:00:00+00:00"},
        "b.mp4": {"channel": "tiktok", "status": "pending", "scheduledAt": "2026-12-01T13:20:00+00:00"},
        "c.mp4": {"channel": "tiktok", "status": "pending", "scheduledAt": "2026-12-01T18:40:00+00:00"},
    }
    slot = next_tiktok_slot(schedule, started_at=start, now=now)
    assert slot > now
    london = slot.astimezone(datetime.timezone.utc)
    assert london.date() >= datetime.date(2026, 12, 2)


def test_publish_gate_blocks_bursts():
    start = "2026-12-20T08:00:00+00:00"
    now = datetime.datetime(2026, 12, 20, 18, 0, tzinfo=datetime.timezone.utc)
    schedule = {
        "a.mp4": {
            "channel": "tiktok",
            "status": "done",
            "tiktokDoneAt": "2026-12-20T17:50:00+00:00",
        }
    }
    ok, reason = can_publish_tiktok_now(schedule, started_at=start, now=now)
    assert ok is False
    assert "slot" in reason or "cap" in reason


def test_disk_budget_never_deletes_unposted_and_caps_peak():
    ok, _ = can_start_tiktok_work(
        free_bytes=2 * 1024 * 1024 * 1024,
        tiktok_bytes=20 * 1024 * 1024,
        finished_unposted=3,
    )
    assert ok is True
    blocked, reason = can_start_tiktok_work(
        free_bytes=2 * 1024 * 1024 * 1024,
        tiktok_bytes=20 * 1024 * 1024,
        finished_unposted=10,
    )
    assert blocked is False
    assert "10" in reason
    peak, peak_reason = can_start_tiktok_work(
        free_bytes=2 * 1024 * 1024 * 1024,
        tiktok_bytes=200 * 1024 * 1024,
        finished_unposted=2,
    )
    assert peak is False
    assert "budget" in peak_reason
    floor, floor_reason = can_start_tiktok_work(
        free_bytes=200 * 1024 * 1024,
        tiktok_bytes=10 * 1024 * 1024,
        finished_unposted=1,
    )
    assert floor is False
    assert "floor" in floor_reason
    # A podcast download can leave ~1.2 GB free, below the 1.5 GB YouTube pause.
    below_youtube_pause, _ = can_start_tiktok_work(
        free_bytes=int(1.2 * 1024 * 1024 * 1024),
        tiktok_bytes=10 * 1024 * 1024,
        finished_unposted=0,
    )
    assert below_youtube_pause is True


def test_pick_moments_works_without_captions():
    moments = pick_moments(
        duration=3 * 3600,
        heatmap=[{"start_time": 1200, "end_time": 1230, "value": 0.9}],
        chapters=[{"start_time": 100, "end_time": 400, "title": "Speed finds the aux cord"}],
        captions=[],
        limit=2,
    )
    assert moments
    assert all(item["reason"] in ("heatmap", "chapter") for item in moments)


def test_pick_moments_uses_heatmap_and_stays_short():
    moments = pick_moments(
        duration=3 * 3600,
        heatmap=[
            {"start_time": 1200, "end_time": 1230, "value": 0.9},
            {"start_time": 5400, "end_time": 5440, "value": 0.8},
        ],
        chapters=[{"start_time": 100, "end_time": 400, "title": "intro"}],
        captions=[{"start": 50, "end": 54, "text": "oh my god bro"}],
        limit=3,
    )
    assert moments
    for moment in moments:
        length = moment["end"] - moment["start"]
        assert 15 <= length <= 35
        assert moment["end"] < 3 * 3600


def test_section_download_never_covers_a_full_stream():
    start, end = section_download_bounds(1000, 1028, duration=4 * 3600)
    assert end - start <= 45
    assert start > 0
    assert end < 4 * 3600


def test_destination_fail_closed():
    ok, _ = destination_matches(
        {"id": "acc1", "platform": "tiktok", "username": "yteditsss_", "status": "connected"},
        expected_handle="yteditsss_",
        expected_account_id="acc1",
    )
    assert ok is True
    bad, reason = destination_matches(
        {"id": "acc1", "platform": "tiktok", "username": "someoneelse", "status": "connected"},
        expected_handle="yteditsss_",
    )
    assert bad is False
    assert "does not match" in reason
    yt, yt_reason = destination_matches(
        {"id": "acc1", "platform": "youtube", "username": "yteditsss_", "status": "connected"},
        expected_handle="yteditsss_",
    )
    assert yt is False
    assert "tiktok" in yt_reason


def test_speed_channel_allowlist_and_caption_credit():
    assert is_speed_channel_id("UCWsDFcIhY2DBi3GB5uykGXA")
    assert not is_speed_channel_id("UCnotspeed")
    title = playful_title("who gave bro these ideas", 0)
    assert "😭" in title or "🤣" in title
    assert "DJKhalid" not in title
    caption = tiktok_caption(title)
    assert "Credit: IShowSpeed" in caption


def test_titles_come_from_clip_content_not_example_fallbacks():
    first = playful_title("Oh", 1, video_title="I JOINED BTS!")
    second = playful_title("Jamal snatched the chicken", 1, video_title="KFC stream")
    third = playful_title("", 1, video_title="", chapter_title="Speed finds the aux cord")
    assert "DJKhalid" not in first
    assert "BTS" in first
    assert "Jamal" in second or "chicken" in second.lower()
    assert "aux" in third.lower()
    assert first != second


def test_weak_speech_is_skipped_unless_heatmap_is_strong():
    assert section_is_weak("Oh") is True
    assert section_is_weak("who gave bro these ideas") is False
    assert moment_is_visually_strong({"reason": "heatmap", "score": 3.9}) is True
    assert moment_is_visually_strong({"reason": "spaced", "score": 0.4}) is False


def test_title_banner_keeps_emoji_inside_the_white_box(tmp_path):
    out = tmp_path / "title.png"
    render_title_banner("Who gave bro these ideas 😭🤣", str(out))
    from PIL import Image
    image = Image.open(out)
    assert image.width > 200
    assert image.height > 40
    # Right edge should still be white box, not a cropped-off emoji sitting outside.
    pixel = image.getpixel((image.width - 3, image.height // 2))
    assert pixel[0] > 240 and pixel[1] > 240 and pixel[2] > 240


def test_face_crop_filter_falls_back_when_size_unknown():
    filt = face_crop_filter("/no/such/video.mp4", 0.8)
    assert "crop=1080:1920" in filt


def test_captions_follow_cue_timing_instead_of_crossing_cues():
    from tiktok_speed import build_tiktok_ass
    ass = build_tiktok_ass(
        [],
        12.0,
        cues=[
            {"start": 0.0, "end": 4.0, "text": "who gave bro these ideas"},
            {"start": 4.0, "end": 8.0, "text": "speed was not ready for that"},
        ],
        clip_start=0.0,
        clip_end=12.0,
    )
    assert "who gave bro these" in ass
    assert "speed was not ready" in ass
    assert "0:00:04.00" in ass
    assert "ready for that chat" not in ass

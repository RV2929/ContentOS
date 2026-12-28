import datetime
import importlib

import scheduler_queue


def test_default_youtube_daily_cap_is_20(monkeypatch):
    monkeypatch.delenv("YT_DAILY_CAP", raising=False)
    monkeypatch.delenv("DAILY_UPLOAD_CAP", raising=False)
    monkeypatch.delenv("DAILY_CAP_YT", raising=False)
    importlib.reload(scheduler_queue)
    assert scheduler_queue.daily_cap_yt() == 20
    assert scheduler_queue.DAILY_CAP_YT == 20


def test_youtube_daily_cap_reads_env_aliases(monkeypatch):
    monkeypatch.setenv("YT_DAILY_CAP", "12")
    monkeypatch.delenv("DAILY_UPLOAD_CAP", raising=False)
    assert scheduler_queue.daily_cap_yt() == 12

    monkeypatch.delenv("YT_DAILY_CAP", raising=False)
    monkeypatch.setenv("DAILY_UPLOAD_CAP", "15")
    assert scheduler_queue.daily_cap_yt() == 15


def test_allocate_slots_allows_twenty_clips_on_one_day(monkeypatch):
    monkeypatch.delenv("YT_DAILY_CAP", raising=False)
    monkeypatch.delenv("DAILY_UPLOAD_CAP", raising=False)
    monkeypatch.delenv("DAILY_CAP_YT", raising=False)

    tz = datetime.timezone.utc
    # Late on the 27th so every slot that day has elapsed and the next 20
    # clips fill 28 Dec, with the 21st rolling to 29 Dec.
    now = datetime.datetime(2026, 12, 27, 23, 59, tzinfo=tz)
    filenames = [f"clip{i:02d}.mp4" for i in range(1, 22)]
    slots = scheduler_queue.allocate_slots({}, "podcast", filenames, now=now)

    first_day = datetime.date(2026, 12, 28)
    days = {slots[name].astimezone(tz).date() for name in filenames[:20]}
    assert days == {first_day}
    assert slots[filenames[20]].astimezone(tz).date() == datetime.date(2026, 12, 29)

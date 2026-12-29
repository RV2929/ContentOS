from analyzer import clip_limits_for_duration, select_distinct_clips


def test_clip_ceiling_scales_with_episode_length(monkeypatch):
    monkeypatch.delenv("CLIPS_MIN_COUNT", raising=False)
    monkeypatch.delenv("CLIPS_MAX_COUNT", raising=False)
    monkeypatch.delenv("CLIPS_PER_HOUR", raising=False)

    assert clip_limits_for_duration(20 * 60) == (3, 3)
    assert clip_limits_for_duration(57 * 60) == (3, 10)
    assert clip_limits_for_duration(2 * 3600 + 6 * 60) == (3, 20)
    assert clip_limits_for_duration(3 * 3600) == (3, 20)


def test_clip_ceiling_reads_env(monkeypatch):
    monkeypatch.setenv("CLIPS_MAX_COUNT", "12")
    monkeypatch.setenv("CLIPS_PER_HOUR", "6")
    assert clip_limits_for_duration(2 * 3600) == (3, 12)


def test_select_distinct_clips_drops_overlaps_and_duplicate_titles():
    clips = [
        {"start": 10, "end": 40, "title": "HARD MONDAYS"},
        {"start": 30, "end": 55, "title": "OVERLAP STORY"},
        {"start": 80, "end": 110, "title": "HARD MONDAYS"},
        {"start": 140, "end": 170, "title": "FOURTH QUARTER"},
    ]
    kept = select_distinct_clips(clips, max_count=10, gap_s=12)
    titles = [c["title"] for c in kept]
    assert titles == ["HARD MONDAYS", "FOURTH QUARTER"]


def test_select_distinct_clips_does_not_pad_to_max():
    clips = [
        {"start": 10, "end": 40, "title": "ONE"},
        {"start": 80, "end": 110, "title": "TWO"},
    ]
    kept = select_distinct_clips(clips, max_count=20, gap_s=12)
    assert len(kept) == 2

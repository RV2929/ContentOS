from clip_boundaries import (
    CLIPS_MAX_DURATION,
    CLIPS_MIN_DURATION,
    refine_clip_candidates,
    snap_clip_window,
    starts_mid_sentence,
)


TRANSCRIPT = {
    "segments": [
        {
            "start": 0.0,
            "end": 12.0,
            "text": "I walked into the gym and everyone stared.",
            "words": [
                {"word": "I", "start": 0.0, "end": 0.2},
                {"word": "walked", "start": 0.2, "end": 0.6},
                {"word": "into", "start": 0.6, "end": 0.9},
                {"word": "the", "start": 0.9, "end": 1.1},
                {"word": "gym", "start": 1.1, "end": 1.5},
                {"word": "and", "start": 1.5, "end": 1.7},
                {"word": "everyone", "start": 1.7, "end": 2.2},
                {"word": "stared.", "start": 2.2, "end": 2.8},
            ],
        },
        {
            "start": 3.0,
            "end": 28.0,
            "text": "The coach said discipline beats talent every single day.",
            "words": [
                {"word": "The", "start": 10.0, "end": 10.2},
                {"word": "coach", "start": 10.2, "end": 10.6},
                {"word": "said", "start": 10.6, "end": 10.9},
                {"word": "discipline", "start": 10.9, "end": 11.5},
                {"word": "beats", "start": 11.5, "end": 11.9},
                {"word": "talent", "start": 11.9, "end": 12.4},
                {"word": "every", "start": 12.4, "end": 12.8},
                {"word": "single", "start": 12.8, "end": 13.2},
                {"word": "day.", "start": 13.2, "end": 13.6},
            ],
        },
        {
            "start": 40.0,
            "end": 78.0,
            "text": "That is why the rival called him out in public.",
            "words": [
                {"word": "That", "start": 40.0, "end": 40.3},
                {"word": "is", "start": 40.3, "end": 40.5},
                {"word": "why", "start": 40.5, "end": 40.8},
                {"word": "the", "start": 40.8, "end": 41.0},
                {"word": "rival", "start": 41.0, "end": 41.5},
                {"word": "called", "start": 41.5, "end": 41.9},
                {"word": "him", "start": 41.9, "end": 42.1},
                {"word": "out", "start": 42.1, "end": 42.4},
                {"word": "in", "start": 42.4, "end": 42.6},
                {"word": "public.", "start": 42.6, "end": 43.2},
            ],
        },
    ]
}


def test_duration_window_is_twenty_to_sixty_seconds():
    assert CLIPS_MIN_DURATION == 20
    assert CLIPS_MAX_DURATION == 60


def test_mid_sentence_start_snaps_back_to_the_complete_line():
    assert starts_mid_sentence(
        [
            {"word": "I", "start": 0.0, "end": 0.2},
            {"word": "walked", "start": 0.2, "end": 0.6},
            {"word": "into", "start": 0.6, "end": 0.9},
            {"word": "the", "start": 0.9, "end": 1.1},
            {"word": "gym.", "start": 1.1, "end": 1.5},
        ],
        0.7,
    )
    window = snap_clip_window(10.7, 42.0, TRANSCRIPT)
    assert window is not None
    start, end = window
    assert start == 10.0
    assert 20 <= (end - start) <= 60


def test_clips_longer_than_sixty_seconds_are_capped():
    window = snap_clip_window(0.0, 89.0, TRANSCRIPT)
    assert window is not None
    start, end = window
    assert end - start <= 60


def test_refine_drops_clips_that_cannot_stand_alone():
    kept = refine_clip_candidates(
        [
            {"start": 10.7, "end": 42.0, "title": "DISCIPLINE"},
            {"start": 42.5, "end": 43.2, "title": "TOO SHORT"},
        ],
        TRANSCRIPT,
    )
    assert len(kept) == 1
    assert kept[0]["title"] == "DISCIPLINE"
    assert kept[0]["start"] == 10.0

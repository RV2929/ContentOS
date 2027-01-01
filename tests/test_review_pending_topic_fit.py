from review_pending_topic_fit import review_pending_topic_fit


def test_pending_off_topic_clip_is_held_not_deleted():
    schedule = {
        "sheridan.mp4": {
            "status": "pending",
            "channel": "founders",
            "title": "Taylor Sheridan on Yellowstone",
            "transcriptExcerpt": "Taylor Sheridan talks about writing Yellowstone.",
            "scheduledAt": "2027-01-02T00:00:00Z",
        },
        "published.mp4": {
            "status": "done",
            "channel": "founders",
            "title": "Taylor Sheridan on Yellowstone",
            "videoId": "abc123",
            "scheduledAt": "2026-12-01T00:00:00Z",
        },
    }
    summary = review_pending_topic_fit(schedule, move_files=False)
    assert summary["reviewed"] == 1
    assert summary["held"] == 1
    assert summary["skippedPublished"] == 1
    assert schedule["sheridan.mp4"]["status"] == "pending"
    assert schedule["sheridan.mp4"]["topicFitHold"] is True
    assert schedule["published.mp4"]["channel"] == "founders"
    assert "topicFitHold" not in schedule["published.mp4"]


def test_pending_clip_is_reassigned_when_another_channel_fits():
    schedule = {
        "psych.mp4": {
            "status": "pending",
            "channel": "founders",
            "title": "Why manipulation ruins relationships",
            "transcriptExcerpt": "A psychologist explains manipulation, parenting, and relationship anxiety.",
            "scheduledAt": "2027-01-02T00:00:00Z",
        }
    }
    summary = review_pending_topic_fit(schedule, move_files=False)
    assert summary["reassigned"] == 1
    assert schedule["psych.mp4"]["channel"] == "minddecoded"
    assert schedule["psych.mp4"]["topicFitHold"] is False
    assert schedule["psych.mp4"]["status"] == "pending"

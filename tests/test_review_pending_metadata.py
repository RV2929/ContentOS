from review_pending_metadata import is_pending_unposted, is_published, review_entry, review_pending_schedule


FUNERAL_JOKE_TRANSCRIPT = (
    "Everybody eventually dies. Buffett said it well. You're going to be remembered "
    "for how you treated people when nobody was looking. When we die and we do an "
    "open funeral call, I will take the over that I have way more people at mine than yours."
)


def test_published_clips_are_left_alone():
    entry = {
        "status": "done",
        "channel": "founders",
        "title": "Warren Buffett Dies at 96 🕊️ | Legacy Meets Dark Humor",
        "description": "The Oracle of Omaha's final tribute takes an unexpected comedic turn.",
        "videoId": "c4i-ZDutW_Q",
        "scheduledAt": "2026-12-31T23:05:08.652Z",
    }
    assert is_published(entry) is True
    assert is_pending_unposted(entry) is False
    schedule = {"published.mp4": dict(entry)}
    summary = review_pending_schedule(schedule, transcribe_missing=False, rewrite=False)
    assert summary["reviewed"] == 0
    assert summary["skippedPublished"] == 1
    assert schedule["published.mp4"]["title"] == entry["title"]
    assert schedule["published.mp4"]["channel"] == "founders"


def test_pending_review_corrects_metadata_without_changing_channel_or_deleting():
    entry = {
        "status": "pending",
        "channel": "founders",
        "title": "Warren Buffett Dies at 96 🕊️ | Legacy Meets Dark Humor",
        "description": "The Oracle of Omaha's final tribute takes an unexpected comedic turn.",
        "scheduledAt": "2027-01-01T11:05:08.652Z",
        "speakerHashtag": "#warrenbuffett",
        "topicalHashtags": ["#Legacy", "#Tributes"],
        "hookTitle": "BUFFETT QUOTE ON CHARACTER",
        "transcriptExcerpt": FUNERAL_JOKE_TRANSCRIPT,
    }
    updated = review_entry("clip.mp4", entry, transcript=FUNERAL_JOKE_TRANSCRIPT, rewrite=False)
    assert updated["channel"] == "founders"
    assert updated["status"] == "pending"
    assert updated["scheduledAt"] == entry["scheduledAt"]
    assert "dies at 96" not in updated["title"].lower()
    assert "final tribute" not in updated["description"].lower()
    assert updated["metadataCorrected"] is True
    assert updated["metadataReviewedAt"]
    assert "fileDeleted" not in updated


def test_hashtag_only_description_is_filled_from_transcript():
    entry = {
        "status": "pending",
        "channel": "minddecoded",
        "title": "A speaker talks about being remembered",
        "description": "#Shorts #mindset #psychology",
        "scheduledAt": "2027-01-03T23:05:08.652Z",
        "hookTitle": "BUFFETT QUOTE ON CHARACTER",
        "transcriptExcerpt": FUNERAL_JOKE_TRANSCRIPT,
        "metadataReviewedAt": "2027-01-01T00:00:00Z",
        "metadataGuardVersion": 1,
    }
    updated = review_entry("clip.mp4", entry, transcript=FUNERAL_JOKE_TRANSCRIPT, rewrite=False)
    body = updated["description"].split("\n\n#")[0]
    assert "#Shorts" not in body
    assert len(body) > 24
    assert updated["status"] == "pending"
    assert updated["channel"] == "minddecoded"


def test_misleading_burned_in_hook_is_flagged_not_deleted():
    entry = {
        "status": "pending",
        "channel": "founders",
        "title": "Buffett quote on being remembered",
        "description": "A speaker recalls a Buffett line about character.",
        "scheduledAt": "2027-01-03T23:05:08.652Z",
        "hookTitle": "WARREN BUFFETT DIES AT 96",
        "transcriptExcerpt": FUNERAL_JOKE_TRANSCRIPT,
    }
    updated = review_entry("clip.mp4", entry, transcript=FUNERAL_JOKE_TRANSCRIPT, rewrite=False)
    assert updated["hookNeedsReview"] is True
    assert updated["status"] == "pending"
    assert updated["channel"] == "founders"

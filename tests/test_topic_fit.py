from topic_fit import apply_topic_fit, decide_topic_fit, source_channel_decision


def test_founders_holds_taylor_sheridan_and_navy_seal_clips():
    sheridan = decide_topic_fit(
        "Taylor Sheridan explains how Yellowstone gets written",
        "founders",
    )
    seal = decide_topic_fit(
        "A Navy Seal team story about BUD/S training",
        "founders",
    )
    assert sheridan["action"] == "hold"
    assert sheridan["hold"] is True
    assert seal["action"] == "hold"
    assert seal["hold"] is True


def test_clipperz_holds_football_and_deprioritises_old_mma_nostalgia():
    football = decide_topic_fit(
        "Premier League footballer scores a last-minute goal",
        "podcast",
    )
    nostalgia = decide_topic_fit(
        "Ken Shamrock tells an old-school MMA nostalgia story",
        "podcast",
    )
    current = decide_topic_fit(
        "UFC fighter calls out a rival before fight night beef",
        "podcast",
    )
    assert football["hold"] is True
    assert nostalgia["hold"] is False
    assert current["score"] > nostalgia["score"]


def test_psychology_clip_on_founders_is_reassigned_to_minddecoded():
    decision = decide_topic_fit(
        "A psychologist explains manipulation in relationships and parenting anxiety",
        "founders",
    )
    assert decision["action"] == "reassign"
    assert decision["channel"] == "minddecoded"
    assert decision["hold"] is False


def test_source_video_can_be_rerouted_by_channel_fit():
    decision = source_channel_decision(
        "How founders use AI to raise money and grow a startup",
        "podcast",
    )
    assert decision["action"] == "reassign"
    assert decision["channel"] == "founders"


def test_apply_topic_fit_never_deletes_and_marks_holds():
    entry = {
        "status": "pending",
        "channel": "founders",
        "title": "Taylor Sheridan on Yellowstone",
        "transcriptExcerpt": "Taylor Sheridan talks about writing Yellowstone scenes.",
        "scheduledAt": "2027-01-02T00:00:00Z",
    }
    updated = apply_topic_fit(entry, "founders")
    assert updated["status"] == "pending"
    assert updated["topicFitHold"] is True
    assert updated["channel"] == "founders"

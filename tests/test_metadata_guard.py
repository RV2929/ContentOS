from metadata_guard import (
    check_metadata,
    check_text,
    ensure_grounded_fields,
    fallback_hook,
    transcript_reports_death,
)


FUNERAL_JOKE_TRANSCRIPT = (
    "Everybody eventually dies. Okay, we're all going to the same place. Act accordingly. "
    "Buffett said it well. He said, \"Everybody eventually dies.\" And you're going to be "
    "remembered for how you treated people when nobody was looking. And you chose to "
    "absolutely disregard that advice. When we die and we do an open funeral call, I will "
    "take the over that I have way more people at mine than yours. Yeah. That's because "
    "they're going to be there to collect the money you owe them."
)

FATHER_HYPOTHETICAL_TRANSCRIPT = (
    "The idea that I would look at my children and my grandchildren in the eyes and say, "
    "\"Not you, them.\" And at the point where I'm like, \"No, not you,\" it's just an "
    "incredible testament to my failure as a father. That's how I would look at it."
)

BOOMER_QUOTE_TRANSCRIPT = (
    "He said, \"It really does feel like the defining boomer move. You hoard vast wealth "
    "and shortchange your grandkids in favor of handing out a million needles to drug "
    "addicts so the New York Times writes nice things about you.\""
)

DEATH_NEWS_TRANSCRIPT = (
    "Warren Buffett passed away on Tuesday the age of 96. Rest in peace."
)


def test_funeral_joke_is_not_a_buffett_death_report():
    assert transcript_reports_death(FUNERAL_JOKE_TRANSCRIPT, "Warren Buffett") is False
    issues = check_text(
        "Warren Buffett Dies at 96 🕊️ | Legacy Meets Dark Humor",
        FUNERAL_JOKE_TRANSCRIPT,
        field="title",
    )
    assert issues
    desc_issues = check_text(
        "The Oracle of Omaha's final tribute takes an unexpected comedic turn.",
        FUNERAL_JOKE_TRANSCRIPT,
        field="description",
    )
    assert desc_issues


def test_actual_death_report_can_be_titled_as_news():
    assert transcript_reports_death(DEATH_NEWS_TRANSCRIPT, "Warren Buffett") is True
    issues = check_text(
        "Warren Buffett Dies at 96",
        DEATH_NEWS_TRANSCRIPT,
        field="title",
    )
    assert issues == []


def test_hypothetical_fatherhood_remark_cannot_become_buffett_failed_his_children():
    issues = check_metadata(
        {
            "title": "NOT You, Them: A Father's FAILURE 💔 Buffett's Choice",
            "description": (
                "Genuinely emotional take on legacy and fatherhood—framing Buffett's "
                "charity decision as a personal failure to his own children."
            ),
        },
        FATHER_HYPOTHETICAL_TRANSCRIPT,
    )
    assert issues


def test_quoted_boomer_joke_must_be_attributed():
    issues = check_text(
        "A sharp one-liner mocking Buffett for hoarding wealth from his grandkids just to win favorable press.",
        BOOMER_QUOTE_TRANSCRIPT,
        field="description",
    )
    assert issues
    attributed = check_text(
        "A speaker quotes a producer joke about a boomer move that hoards wealth from grandkids.",
        BOOMER_QUOTE_TRANSCRIPT,
        field="description",
    )
    assert attributed == []


def test_ensure_grounded_fields_replaces_misleading_death_title():
    grounded, issues = ensure_grounded_fields(
        {
            "title": "Warren Buffett Dies at 96 🕊️ | Legacy Meets Dark Humor",
            "description": "The Oracle of Omaha's final tribute takes an unexpected comedic turn.",
            "hook": "BUFFETT DIES AT 96",
        },
        FUNERAL_JOKE_TRANSCRIPT,
        rewrite=False,
    )
    assert issues
    assert "dies at 96" not in grounded["title"].lower()
    assert "final tribute" not in grounded["description"].lower()
    assert check_metadata(grounded, FUNERAL_JOKE_TRANSCRIPT) == []


def test_fallback_hook_uses_transcript_words():
    hook = fallback_hook(FUNERAL_JOKE_TRANSCRIPT)
    assert hook
    assert "DIES AT 96" not in hook
    assert check_text(hook, FUNERAL_JOKE_TRANSCRIPT, field="hook") == []

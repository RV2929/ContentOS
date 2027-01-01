from channel_branding import display_name_for, follow_line_for, watermark_text_for
from clipper import _watermark_filter, watermark_text_for_channel


def test_each_youtube_channel_has_its_own_handle_and_follow_line():
    assert watermark_text_for("podcast") == "@Clipperz29"
    assert watermark_text_for("minddecoded") == "@MindDecoded29x"
    assert watermark_text_for("founders") == "@Founders29x"
    assert follow_line_for("podcast") == "Follow @Clipperz29 for daily clips"
    assert follow_line_for("minddecoded") == "Follow @MindDecoded29x for daily clips"
    assert follow_line_for("founders") == "Follow @Founders29x for daily clips"
    assert display_name_for("founders") == "Founders29x"
    assert display_name_for("streamers") == "Founders29x"


def test_watermark_filter_burns_one_channel_handle_in_the_top_left():
    founders = _watermark_filter("ov", "wm", channel="founders")
    assert founders.count("drawtext=") == 1
    assert "@Founders29x" in founders
    assert "@Clipperz29" not in founders
    assert "x=24:y=28" in founders
    assert "(h-th)/2" not in founders
    mind = _watermark_filter("ov", "wm", channel="minddecoded")
    assert mind.count("drawtext=") == 1
    assert "@MindDecoded29x" in mind
    assert watermark_text_for_channel("football") == "@MindDecoded29x"

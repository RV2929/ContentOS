from scheduler_queue import normalize_channel
from clipper import clips_dir_for


def test_normalize_channel_accepts_rebranded_and_legacy_keys():
    assert normalize_channel("podcast") == "podcast"
    assert normalize_channel("minddecoded") == "minddecoded"
    assert normalize_channel("football") == "minddecoded"
    assert normalize_channel("founders") == "founders"
    assert normalize_channel("streamers") == "founders"
    assert normalize_channel("tiktok") == "tiktok"
    assert normalize_channel("yteditsss_") == "tiktok"
    assert normalize_channel(None) == "podcast"


def test_clips_dir_for_uses_canonical_channel_folders():
    assert clips_dir_for("football").endswith("/minddecoded")
    assert clips_dir_for("streamers").endswith("/founders")
    assert clips_dir_for("minddecoded").endswith("/minddecoded")
    assert clips_dir_for("founders").endswith("/founders")
    assert clips_dir_for("tiktok").endswith("/tiktok")
    assert clips_dir_for("podcast").endswith("/podcast")

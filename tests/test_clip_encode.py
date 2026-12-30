from clipper import CLIP_CRF, _audio_encode_args, _video_encode_args


def test_clip_encode_defaults_to_crf_26():
    assert CLIP_CRF == "26"
    assert _video_encode_args() == ["-c:v", "libx264", "-preset", "fast", "-crf", "26"]
    assert _audio_encode_args() == ["-c:a", "aac", "-b:a", "128k"]

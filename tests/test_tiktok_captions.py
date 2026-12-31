import unittest
from unittest.mock import patch

import tiktok_speed


class FakeResponse:
    def __init__(self, status, text=""):
        self.status_code = status
        self.text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"{self.status_code} error")


class CaptionFallbackTests(unittest.TestCase):
    def test_caption_429_retries_then_returns_empty_for_whisper_fallback(self):
        calls = {"n": 0}

        def fake_get(url, timeout=30):
            calls["n"] += 1
            if calls["n"] < 3:
                return FakeResponse(429, "slow down")
            return FakeResponse(200, "WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nwho gave bro these ideas\n")

        info = {
            "automatic_captions": {
                "en": [{"ext": "vtt", "url": "https://example.test/caps.vtt"}],
            }
        }
        with patch("requests.get", side_effect=fake_get), patch("tiktok_speed.time.sleep"):
            cues = tiktok_speed.fetch_captions(info)
        self.assertEqual(calls["n"], 3)
        self.assertTrue(cues)
        self.assertIn("who gave bro these ideas", cues[0]["text"])

    def test_missing_caption_track_returns_empty(self):
        self.assertEqual(tiktok_speed.fetch_captions({}), [])

    def test_section_uses_local_transcript_when_youtube_captions_are_thin(self):
        with patch("tiktok_speed.transcribe_section", return_value=[
            {"start": 10.0, "end": 14.0, "text": "who gave bro these ideas"},
        ]) as mocked:
            cues = tiktok_speed.captions_for_section([], "/tmp/section.mp4", 10.0, 30.0, 8.5)
        mocked.assert_called_once()
        self.assertEqual(cues[0]["text"], "who gave bro these ideas")

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import instagram_poster as ig


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        self.ok = 200 <= status < 300
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


class InstagramPosterTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(
            "os.environ",
            {
                "IG_USER_ID": "17841400000000000",
                "IG_ACCESS_TOKEN": "test-token",
                "VIDEO_BASE_URL": "https://contentos.example",
            },
            clear=False,
        )
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_publish_flow_creates_polls_and_publishes(self):
        calls = []

        def fake_request(method, url, params=None, data=None, timeout=60):
            calls.append((method, url, params, data))
            if method == "POST" and url.endswith("/media"):
                self.assertEqual(data["media_type"], "REELS")
                self.assertTrue(data["video_url"].startswith("https://contentos.example/clips/"))
                return FakeResponse({"id": "container-1"})
            if method == "GET" and "container-1" in url:
                return FakeResponse({"status_code": "FINISHED"})
            if method == "POST" and url.endswith("/media_publish"):
                self.assertEqual(data["creation_id"], "container-1")
                return FakeResponse({"id": "media-99"})
            raise AssertionError(f"unexpected request {method} {url}")

        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "clip.mp4"
            clip.write_bytes(b"fake")
            with patch("instagram_poster.requests.request", side_effect=fake_request):
                with patch("instagram_poster.time.sleep", return_value=None):
                    result = ig.post_video(str(clip), "Hello reel")

        self.assertTrue(result["ok"])
        self.assertEqual(result["updateId"], "media-99")
        methods = [c[0] for c in calls]
        self.assertEqual(methods, ["POST", "GET", "POST"])

    def test_error_status_fails_cleanly(self):
        def fake_request(method, url, params=None, data=None, timeout=60):
            if method == "POST" and url.endswith("/media"):
                return FakeResponse({"id": "container-err"})
            if method == "GET":
                return FakeResponse({"status_code": "ERROR", "status": "bad video"})
            raise AssertionError("publish should not run")

        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "clip.mp4"
            clip.write_bytes(b"fake")
            with patch("instagram_poster.requests.request", side_effect=fake_request):
                with patch("instagram_poster.time.sleep", return_value=None):
                    result = ig.post_video(str(clip), "Hello reel")

        self.assertFalse(result["ok"])
        self.assertIn("ERROR", result["error"])

    def test_missing_https_base_url(self):
        with patch.dict("os.environ", {"VIDEO_BASE_URL": "http://localhost:3000", "PUBLIC_URL": ""}, clear=False):
            with self.assertRaises(RuntimeError):
                ig.public_video_url(Path("clip.mp4"))


if __name__ == "__main__":
    unittest.main()

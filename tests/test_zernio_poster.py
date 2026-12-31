import json
import unittest
from unittest.mock import patch

import zernio_poster as zp


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        self.ok = 200 <= status < 300
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


class ZernioPosterTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(
            "os.environ",
            {
                "ZERNIO_API_KEY": "sk_test",
                "TIKTOK_HANDLE": "yteditsss_",
                "ZERNIO_TIKTOK_ACCOUNT_ID": "acc_speed",
                "TIKTOK_PUBLISH_ENABLED": "1",
            },
            clear=False,
        )
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_publish_disabled_by_default_switch(self):
        with patch.dict("os.environ", {"TIKTOK_PUBLISH_ENABLED": "0"}):
            with self.assertRaises(zp.ZernioError) as ctx:
                zp.publish_clip("/tmp/missing.mp4", "hi")
            self.assertIn("TIKTOK_PUBLISH_ENABLED", str(ctx.exception))

    def test_fail_closed_when_handle_mismatches(self):
        def fake_request(method, url, **kwargs):
            if method == "GET" and url.endswith("/accounts/acc_speed"):
                return FakeResponse({
                    "id": "acc_speed",
                    "platform": "tiktok",
                    "username": "wronghandle",
                    "status": "connected",
                })
            raise AssertionError(f"unexpected {method} {url}")

        with self.assertRaises(zp.ZernioError) as ctx:
            zp.resolve_locked_account(request=fake_request)
        self.assertIn("destination check failed", str(ctx.exception))

    def test_verify_accepts_locked_account(self):
        def fake_request(method, url, **kwargs):
            if method == "GET" and url.endswith("/accounts/acc_speed"):
                return FakeResponse({
                    "id": "acc_speed",
                    "platform": "tiktok",
                    "username": "yteditsss_",
                    "status": "connected",
                    "needsReconnection": False,
                    "isEnabled": True,
                })
            if method == "GET" and url.endswith("/publishing-limits"):
                return FakeResponse({
                    "platform": "tiktok",
                    "canPostMore": True,
                    "privacyLevels": [{"value": "PUBLIC_TO_EVERYONE", "label": "Public"}],
                    "creator": {"nickname": "edits", "isVerified": False},
                    "postingLimits": {"maxVideoDurationSec": 600, "interactionSettings": {}},
                })
            raise AssertionError(f"unexpected {method} {url}")

        result = zp.verify_destination(request=fake_request)
        self.assertEqual(result["account"]["username"], "yteditsss_")

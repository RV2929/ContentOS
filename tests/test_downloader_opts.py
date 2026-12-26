import base64
import os
import unittest
from unittest.mock import patch

import downloader


class DownloaderOptsTests(unittest.TestCase):
    def test_proxy_and_cookies_and_pot_defaults(self):
        cookies = base64.b64encode(b"# Netscape HTTP Cookie File\n").decode()
        with patch.dict(os.environ, {
            "YT_PROXY": "http://proxy.example:8080",
            "YT_COOKIES_B64": cookies,
            "YT_POT_PROVIDER": "1",
            "YT_POT_PROVIDER_URL": "http://127.0.0.1:4416",
        }, clear=False):
            opts = downloader._ydl_opts()
        self.assertEqual(opts["proxy"], "http://proxy.example:8080")
        self.assertTrue(opts["cookiefile"])
        self.assertIn("extractor_args", opts)
        self.assertEqual(
            opts["extractor_args"]["youtubepot-bgutilhttp"]["base_url"],
            ["http://127.0.0.1:4416"],
        )


if __name__ == "__main__":
    unittest.main()

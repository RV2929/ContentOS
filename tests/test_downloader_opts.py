import base64
import io
import os
import tempfile
import unittest
from unittest.mock import patch

import downloader


COOKIE_BODY = b"# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tsecret-cookie-value\n"


class DownloaderOptsTests(unittest.TestCase):
    def test_js_runtime_ejs_and_format_fallback(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("YT_COOKIES_B64", None)
            os.environ.pop("YT_COOKIES_FILE", None)
            os.environ.pop("BGUTIL_POT_URL", None)
            os.environ.pop("YT_POT_PROVIDER_URL", None)
            os.environ.pop("YT_PLAYER_CLIENT", None)
            os.environ.pop("YT_PROXY", None)
            opts = downloader._ydl_opts()

        self.assertEqual(opts["js_runtimes"], {"deno": {}, "node": {}})
        self.assertEqual(opts["remote_components"], ["ejs:github"])
        self.assertIn("bestvideo+bestaudio/best", opts["format"])
        self.assertNotIn("extractor_args", opts)

    def test_proxy_and_cookies_logged_without_contents(self):
        cookies = base64.b64encode(COOKIE_BODY).decode()
        stdout = io.StringIO()
        with patch.dict(os.environ, {
            "YT_PROXY": "http://proxy.example:8080",
            "YT_COOKIES_B64": cookies,
        }, clear=False), patch("sys.stdout", stdout):
            os.environ.pop("BGUTIL_POT_URL", None)
            os.environ.pop("YT_POT_PROVIDER_URL", None)
            opts = downloader._ydl_opts()

        self.assertEqual(opts["proxy"], "http://proxy.example:8080")
        self.assertTrue(opts["cookiefile"])
        with open(opts["cookiefile"], "rb") as handle:
            self.assertEqual(handle.read(), COOKIE_BODY)
        logged = stdout.getvalue()
        self.assertIn("Loaded YouTube cookies from YT_COOKIES_B64", logged)
        self.assertNotIn("secret-cookie-value", logged)
        self.assertNotIn(cookies, logged)

    def test_pot_provider_enabled_only_when_url_configured(self):
        with patch.dict(os.environ, {
            "BGUTIL_POT_URL": "http://bgutil.internal:4416",
            "YT_PLAYER_CLIENT": "mweb,tv",
        }, clear=False):
            opts = downloader._ydl_opts()
        self.assertEqual(
            opts["extractor_args"]["youtubepot-bgutilhttp"]["base_url"],
            ["http://bgutil.internal:4416"],
        )
        self.assertEqual(opts["extractor_args"]["youtube"]["player_client"], ["mweb", "tv"])

        with patch.dict(os.environ, {
            "YT_POT_PROVIDER_URL": "http://127.0.0.1:4416",
        }, clear=False):
            os.environ.pop("BGUTIL_POT_URL", None)
            opts = downloader._ydl_opts()
        self.assertEqual(
            opts["extractor_args"]["youtubepot-bgutilhttp"]["base_url"],
            ["http://127.0.0.1:4416"],
        )

    def test_cleanup_download_artifacts_removes_partials_not_cookies(self):
        with tempfile.TemporaryDirectory() as tmp:
            partial = os.path.join(tmp, "episode.mp4.part")
            source = os.path.join(tmp, "episode.mp4")
            cookies = os.path.join(tmp, "yt-cookies.txt")
            for path, body in ((partial, b"partial"), (source, b"source"), (cookies, b"cookie")):
                with open(path, "wb") as handle:
                    handle.write(body)
            deleted = downloader.cleanup_download_artifacts(tmp)
            self.assertIn("episode.mp4.part", deleted)
            self.assertIn("episode.mp4", deleted)
            self.assertFalse(os.path.exists(partial))
            self.assertTrue(os.path.exists(cookies))

    def test_plugins_disabled_without_pot_url(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BGUTIL_POT_URL", None)
            os.environ.pop("YT_POT_PROVIDER_URL", None)
            downloader._configure_ytdlp_plugins()
            self.assertEqual(os.environ.get("YTDLP_NO_PLUGINS"), "1")

        with patch.dict(os.environ, {"BGUTIL_POT_URL": "http://127.0.0.1:4416"}, clear=False):
            downloader._configure_ytdlp_plugins()
            self.assertNotIn("YTDLP_NO_PLUGINS", os.environ)


if __name__ == "__main__":
    unittest.main()

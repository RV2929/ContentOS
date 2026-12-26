import os
import unittest
from unittest.mock import patch

import paths


class PathTests(unittest.TestCase):
    def test_env_overrides(self):
        with patch.dict(os.environ, {
            "CLIPS_BASE_DIR": "/data/clips",
            "DOWNLOADS_DIR": "/data/downloads",
            "DATA_DIR": "/data",
        }, clear=False):
            self.assertEqual(str(paths.clips_base_dir()), "/data/clips")
            self.assertEqual(str(paths.downloads_dir()), "/data/downloads")
            self.assertEqual(str(paths.data_dir()), "/data")

    def test_linux_font_resolves(self):
        font = paths.resolve_font_path()
        self.assertTrue(font.endswith(".ttf") or font.endswith(".TTF") or "DejaVu" in font)


if __name__ == "__main__":
    unittest.main()

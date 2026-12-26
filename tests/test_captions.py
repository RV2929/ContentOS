import unittest

from clipper import HOOK_TITLE_SECONDS, _build_ass


WORDS = [
    {"word": "Hello", "start": 0.0, "end": 0.4},
    {"word": "world", "start": 0.4, "end": 0.8},
    {"word": "again", "start": 4.0, "end": 4.4},
]


class CaptionTests(unittest.TestCase):
    def test_hook_title_ends_after_about_three_seconds(self):
        ass = _build_ass(WORDS, "HOOK TITLE", 0.0, 12.0)
        title_lines = [line for line in ass.splitlines() if ",Title," in line]
        self.assertEqual(len(title_lines), 1)
        self.assertIn("0:00:03.00", title_lines[0])
        self.assertLessEqual(HOOK_TITLE_SECONDS, 3.0)

    def test_captions_sit_in_lower_band(self):
        ass = _build_ass(WORDS, "HOOK TITLE", 0.0, 12.0)
        self.assertIn("Style: Caption,", ass)
        self.assertIn(",160,1", ass)
        self.assertIn(",Caption,", ass)

    def test_skip_captions_keeps_hook_only(self):
        ass = _build_ass(WORDS, "HOOK TITLE", 0.0, 12.0, skip_captions=True)
        self.assertIn(",Title,", ass)
        self.assertNotIn(",Caption,", ass)


if __name__ == "__main__":
    unittest.main()

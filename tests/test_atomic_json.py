import json
import os
import tempfile
import unittest
from pathlib import Path

from json_io import atomic_write_json, load_json


class AtomicJsonTests(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "schedule.json"
            atomic_write_json(path, {"clip.mp4": {"status": "pending"}})
            self.assertEqual(load_json(path, {}), {"clip.mp4": {"status": "pending"}})
            leftovers = [p for p in Path(tmp).iterdir() if p.suffix == ".tmp"]
            self.assertEqual(leftovers, [])

    def test_replace_is_atomic_enough_to_keep_valid_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            atomic_write_json(path, {"a": 1})
            atomic_write_json(path, {"a": 2, "b": 3})
            data = json.loads(path.read_text())
            self.assertEqual(data["a"], 2)
            self.assertTrue(os.path.isfile(path))


if __name__ == "__main__":
    unittest.main()

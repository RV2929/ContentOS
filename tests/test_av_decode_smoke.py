import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _missing_decode_deps() -> str | None:
    try:
        import av  # noqa: F401
        from faster_whisper.audio import decode_audio  # noqa: F401
    except ImportError as exc:
        return str(exc)
    return None


@unittest.skipIf(_missing_decode_deps(), "av/faster-whisper not installed")
class AvDecodeSmokeTests(unittest.TestCase):
    def test_two_second_mp4_decodes_with_metadata_errors(self):
        import av
        from faster_whisper.audio import decode_audio
        from paths import ffmpeg_bin

        major = int(str(av.__version__).split(".")[0])
        self.assertGreaterEqual(major, 11)
        self.assertLess(major, 19)

        with tempfile.TemporaryDirectory(prefix="contentos_av_smoke_") as tmp:
            mp4_path = os.path.join(tmp, "smoke.mp4")
            result = subprocess.run(
                [
                    ffmpeg_bin(), "-y",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    "-f", "lavfi", "-i", "color=c=black:s=320x240:d=2",
                    "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", mp4_path,
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr[-800:])
            self.assertTrue(os.path.isfile(mp4_path))

            with av.open(mp4_path, mode="r", metadata_errors="ignore") as container:
                self.assertTrue(any(stream.type == "audio" for stream in container.streams))

            audio = decode_audio(mp4_path)
            self.assertGreaterEqual(int(audio.shape[0]), 16000)


if __name__ == "__main__":
    unittest.main()

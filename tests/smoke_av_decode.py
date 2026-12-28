#!/usr/bin/env python3
"""Prove faster-whisper can decode a tiny MP4 with the installed PyAV."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from paths import ffmpeg_bin


def make_test_mp4(path: str) -> None:
    cmd = [
        ffmpeg_bin(), "-y",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
        "-f", "lavfi", "-i", "color=c=black:s=320x240:d=2",
        "-shortest",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0 or not os.path.isfile(path) or os.path.getsize(path) == 0:
        raise RuntimeError(f"FFmpeg failed to write {path}:\n{result.stderr[-800:]}")


def main() -> int:
    import av
    from faster_whisper.audio import decode_audio

    major = int(str(av.__version__).split(".")[0])
    print(f"av {av.__version__}")
    if not (11 <= major < 19):
        raise SystemExit(f"expected av>=11,<19 so metadata_errors is supported, got {av.__version__}")

    with tempfile.TemporaryDirectory(prefix="contentos_av_smoke_") as tmp:
        mp4_path = os.path.join(tmp, "smoke.mp4")
        make_test_mp4(mp4_path)
        print(f"wrote {mp4_path} ({os.path.getsize(mp4_path)} bytes)")

        with av.open(mp4_path, mode="r", metadata_errors="ignore") as container:
            audio_streams = [s for s in container.streams if s.type == "audio"]
            if not audio_streams:
                raise SystemExit("av.open succeeded but found no audio stream")
            print(f"av.open(..., metadata_errors='ignore') OK ({len(audio_streams)} audio stream)")

        audio = decode_audio(mp4_path)
        samples = int(getattr(audio, "shape", [0])[0])
        if samples < 16000:
            raise SystemExit(f"decode_audio returned too few samples: {samples}")
        print(f"faster_whisper.decode_audio OK ({samples} samples)")

    print("smoke test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

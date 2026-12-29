import os
import subprocess
import tempfile

from clipper import render_emoji_png, resolve_emoji_font_path
from paths import ffmpeg_bin


def test_emoji_font_is_available_on_linux():
    path = resolve_emoji_font_path()
    assert path, "Noto Color Emoji font is required to rasterise overlays"
    assert os.path.isfile(path)


def test_render_emoji_png_and_overlay_frame():
    if not resolve_emoji_font_path():
        raise AssertionError("emoji font missing")

    with tempfile.TemporaryDirectory(prefix="contentos_emoji_") as tmp:
        png = os.path.join(tmp, "fire.png")
        rendered = render_emoji_png("🔥", png, pixel_size=84)
        assert rendered == png
        assert os.path.getsize(png) > 200

        bg = os.path.join(tmp, "bg.png")
        frame = os.path.join(tmp, "frame.png")
        subprocess.run(
            [ffmpeg_bin(), "-y", "-f", "lavfi", "-i", "color=c=black:s=1080x1920:d=1", "-frames:v", "1", bg],
            capture_output=True, check=True,
        )
        overlay = subprocess.run(
            [
                ffmpeg_bin(), "-y", "-i", bg, "-i", png,
                "-filter_complex", "[0][1]overlay=860:430",
                "-frames:v", "1", frame,
            ],
            capture_output=True, text=True,
        )
        assert overlay.returncode == 0, overlay.stderr[-800:]

        raw = subprocess.run(
            [ffmpeg_bin(), "-i", frame, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            capture_output=True, check=True,
        )
        data = raw.stdout
        fire = 0
        for i in range(0, len(data), 3):
            r, g, b = data[i], data[i + 1], data[i + 2]
            if r > 180 and 40 < g < 200 and b < 90:
                fire += 1
        assert fire > 200, f"expected visible emoji pixels in rendered frame, got {fire}"

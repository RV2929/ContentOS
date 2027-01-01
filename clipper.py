"""
Step 4 & 5 — Cut viral clips and crop to 9:16 vertical format.
Reads a .clips.json file, cuts each segment from the source video,
center-crops to 9:16, burns CapCut-style word-by-word captions, and
exports MP4s to the clips/ folder.
"""

import sys
import os
import re
import json
import subprocess
import tempfile

from paths import clips_base_dir, ffmpeg_bin, resolve_font_name, resolve_font_path, resolve_fonts_dir, thumbnails_dir

try:
    import cv2 as _cv2
    _OPENCV = True
except ImportError:
    _OPENCV = False

FFMPEG = ffmpeg_bin()
CLIPS_DIR = str(clips_base_dir())
SOUNDS_DIR = os.path.join(os.path.dirname(__file__), "sounds")


def clips_dir_for(channel: str = "podcast") -> str:
    """clips/<channel>/ — keeps Clipperz29, MindDecoded29, Founders29x, and TikTok output separate."""
    from scheduler_queue import normalize_channel
    return os.path.join(CLIPS_DIR, normalize_channel(channel))

THUMBNAILS_DIR = str(thumbnails_dir())
_WHOOSH_PATH = os.path.join(SOUNDS_DIR, "whoosh.wav")
_IMPACT_PATH = os.path.join(SOUNDS_DIR, "impact.wav")

# Output resolution for vertical clips (TikTok / Reels / Shorts)
OUT_WIDTH = 1080
OUT_HEIGHT = 1920

# How far to zoom out from the tight 9:16 face crop.
# 1.0 = tight (face fills screen). 2.0 = show ~2× more horizontal context
# (chest/shoulders visible). Increase toward 3.0 for more breathing room.
FACE_CROP_EXPAND = 2.0

# One brand watermark per channel, top-left, clear of faces, hook titles, and captions.
WATERMARK_FONT = resolve_font_path()
ASS_FONT_NAME = resolve_font_name()
HOOK_TITLE_SECONDS = float(os.environ.get("HOOK_TITLE_SECONDS", "3"))
# CRF 26 keeps 1080x1920 Shorts looking clean while shrinking files enough
# for a 5 GB volume that also holds a posting backlog.
CLIP_CRF = os.environ.get("CLIP_CRF", "26").strip() or "26"
CLIP_AUDIO_BITRATE = os.environ.get("CLIP_AUDIO_BITRATE", "128k").strip() or "128k"


def _video_encode_args() -> list[str]:
    return ["-c:v", "libx264", "-preset", "fast", "-crf", CLIP_CRF]


def _audio_encode_args() -> list[str]:
    return ["-c:a", "aac", "-b:a", CLIP_AUDIO_BITRATE]


def watermark_text_for_channel(channel: str | None) -> str:
    from channel_branding import watermark_text_for
    return watermark_text_for(channel)


def _watermark_filter(in_label: str, out_label: str, channel: str = "podcast") -> str:
    """
    Burn a single channel handle in the top-left corner.

    Top-left sits above the hook title band, away from the centred face crop
    and the lower caption band (Caption MarginV=160).
    """
    text = watermark_text_for_channel(channel).replace("\\", "\\\\").replace(":", "\\:").replace("'", "")
    if not text:
        return f"[{in_label}]null[{out_label}]"
    wm_font = WATERMARK_FONT.replace("\\", "\\\\").replace(":", "\\:")
    return (
        f"[{in_label}]drawtext=text='{text}':fontfile='{wm_font}':fontsize=28:"
        f"fontcolor=white@0.55:box=1:boxcolor=black@0.35:boxborderw=8:"
        f"x=24:y=28[{out_label}]"
    )


def _fmt_ass_time(seconds: float) -> str:
    """Format seconds as an ASS timestamp (H:MM:SS.CC)."""
    cs = int(round(seconds * 100))
    h = cs // 360000;  cs %= 360000
    m = cs // 6000;    cs %= 6000
    s = cs // 100;     cs %= 100
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _extract_words(transcript: dict) -> list[dict]:
    """Flatten all word-level entries from a WhisperX transcript."""
    words = []
    for seg in transcript.get("segments", []):
        for w in seg.get("words", []):
            if "start" in w and "end" in w and w.get("word", "").strip():
                words.append(w)
    return words


# ASS style definitions — CapCut look: bold white text, black outline
# PlayRes matches the output frame so font sizes are in screen pixels.
_ASS_HEADER = f"""\
[Script Info]
ScriptType: v4.00+
PlayResX: {OUT_WIDTH}
PlayResY: {OUT_HEIGHT}
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{ASS_FONT_NAME},90,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,2,0,1,5,2,2,40,40,160,1
Style: Title,{ASS_FONT_NAME},72,&H0000FFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,8,40,40,420,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _ass_escape(text: str) -> str:
    """Strip ASS control characters from plain text."""
    return text.replace("\\", "").replace("{", "").replace("}", "")


# How many words appear on screen at once in the caption band.
_WORDS_PER_LINE = 4

def _split_emoji_suffix(text: str) -> tuple[str, str]:
    """Split 'HOOK TEXT 🔥😱' into ('HOOK TEXT', '🔥😱').

    Title words are ALL CAPS ASCII; emojis are non-ASCII (ord > 127).
    Walk backwards past any non-ASCII chars and spaces to find the split point.
    """
    s = text.rstrip()
    i = len(s)
    while i > 0 and (ord(s[i - 1]) > 127 or s[i - 1] == " "):
        i -= 1
    return s[:i].rstrip(), s[i:].strip()


def _first_emoji(text: str) -> str:
    _, suffix = _split_emoji_suffix(text or "")
    for ch in suffix:
        if ord(ch) > 127:
            return ch
    return ""


def resolve_emoji_font_path() -> str:
    candidates = [
        os.environ.get("EMOJI_FONT_PATH", "").strip(),
        "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
        "/usr/share/fonts/truetype/noto-color-emoji/NotoColorEmoji.ttf",
        "/usr/share/fonts/noto/NotoColorEmoji.ttf",
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return ""


def render_emoji_png(emoji: str, out_path: str, pixel_size: int = 96) -> str | None:
    """
    Render one emoji to a PNG with Noto Color Emoji.

    libass on Linux does not reliably paint colour emoji glyphs, so overlays
    are rasterised with Pillow and composited by FFmpeg. Noto Color Emoji is a
    bitmap font and only loads at 109px; the result is resized afterwards.
    """
    if not emoji:
        return None
    font_path = resolve_emoji_font_path()
    if not font_path:
        print("  ⚠ No emoji font found — skipping emoji overlay")
        return None
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        print("  ⚠ Pillow is not installed — skipping emoji overlay")
        return None

    try:
        font = ImageFont.truetype(font_path, 109)
        canvas = Image.new("RGBA", (160, 160), (0, 0, 0, 0))
        ImageDraw.Draw(canvas).text((8, 8), emoji, font=font, embedded_color=True)
        bbox = canvas.getbbox()
        if not bbox:
            return None
        cropped = canvas.crop(bbox)
        cropped.thumbnail((pixel_size, pixel_size), Image.Resampling.LANCZOS)
        cropped.save(out_path)
        return out_path
    except Exception as exc:
        print(f"  ⚠ Could not render emoji overlay ({exc})")
        return None


def _title_keywords(title: str) -> set[str]:
    text, _ = _split_emoji_suffix(title or "")
    words = re.findall(r"[A-Za-z0-9']+", text.upper())
    return {w for w in words if len(w) >= 4}


def keyword_highlight_windows(
    words: list[dict],
    title: str,
    clip_start: float,
    clip_end: float,
) -> list[tuple[float, float]]:
    """Clip-relative windows where the highlighted caption word is a hook keyword."""
    keywords = _title_keywords(title)
    if not keywords:
        return []
    windows = []
    clip_dur = clip_end - clip_start
    for word in words:
        token = re.sub(r"[^A-Za-z0-9']+", "", (word.get("word") or "").upper())
        if token not in keywords:
            continue
        start = max(0.0, float(word.get("start", 0.0)) - clip_start)
        end = min(clip_dur, float(word.get("end", 0.0)) - clip_start)
        if end > start:
            windows.append((start, end))
    return windows


def _overlay_enable(windows: list[tuple[float, float]]) -> str:
    if not windows:
        return "0"
    parts = [f"between(t,{start:.3f},{end:.3f})" for start, end in windows]
    return "+".join(parts)


def _build_ass(
    words: list[dict],
    title: str,
    clip_start: float,
    clip_end: float,
    skip_captions: bool = False,
) -> str:
    """
    Return ASS subtitle content with karaoke-style yellow word highlighting.

    Words are grouped into lines of _WORDS_PER_LINE.  For each timing window
    (one per word), all words in the group are shown: the currently-spoken word
    is coloured yellow via an inline \\c override; the rest stay white (the
    style default).  The black outline is part of the style and is unaffected
    by the fill-colour override, so it stays black on both white and yellow
    words.
    """
    clip_dur = clip_end - clip_start

    # Filter words that fall inside this clip and normalise to clip-relative time.
    clip_words = []
    for w in words:
        ws = float(w.get("start", -1))
        we = float(w.get("end", -1))
        if ws < 0 or we < 0:
            continue
        if we <= clip_start or ws >= clip_end:
            continue
        rel_s = max(0.0, ws - clip_start)
        rel_e = min(clip_dur, we - clip_start)
        if rel_e <= rel_s:
            continue
        word = _ass_escape(w.get("word", "").strip().upper())
        if not word:
            continue
        clip_words.append({"word": word, "start": rel_s, "end": rel_e})

    events = [_ASS_HEADER.rstrip()]

    # Hook title — shown only for the first few seconds so it does not sit
    # on top of the rest of the clip.
    if title:
        text_part, _ = _split_emoji_suffix(title)
        title_content = _ass_escape(text_part)
        title_end = min(clip_dur, HOOK_TITLE_SECONDS)
        events.append(
            f"Dialogue: 0,{_fmt_ass_time(0)},{_fmt_ass_time(title_end)},Title,,0,0,0,,{title_content}"
        )

    if skip_captions:
        return "\n".join(events) + "\n"

    # Split into display groups and emit one Dialogue event per word transition.
    groups = [clip_words[i:i + _WORDS_PER_LINE] for i in range(0, len(clip_words), _WORDS_PER_LINE)]
    for group in groups:
        for j, active in enumerate(group):
            # Keep the active word lit until the next word starts (fills inter-word gaps).
            state_start = active["start"]
            state_end = group[j + 1]["start"] if j + 1 < len(group) else active["end"]
            if state_end <= state_start:
                state_end = state_start + 0.04

            # Build the line: yellow for the active word, white (default) for the rest.
            # ASS colour format is &HAABBGGRR — yellow = &H0000FFFF (A=0,B=0,G=FF,R=FF).
            parts = []
            for k, w in enumerate(group):
                if k == j:
                    parts.append(f"{{\\c&H0000FFFF&}}{w['word']}{{\\r}}")
                else:
                    parts.append(w["word"])

            events.append(
                f"Dialogue: 0,{_fmt_ass_time(state_start)},{_fmt_ass_time(state_end)},"
                f"Caption,,0,0,0,,{' '.join(parts)}"
            )

    return "\n".join(events) + "\n"


# ASS style for the TikTok commentary intro — a single centered, auto-wrapped
# block of text (libass handles wrapping; raw ffmpeg drawtext does not).
_INTRO_ASS_HEADER = f"""\
[Script Info]
ScriptType: v4.00+
PlayResX: {OUT_WIDTH}
PlayResY: {OUT_HEIGHT}
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Commentary,{ASS_FONT_NAME},64,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,5,80,80,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _build_intro_ass(commentary_text: str, duration: float) -> str:
    """Return ASS content with the commentary line centered on screen for the intro's duration."""
    text = _ass_escape(commentary_text.strip())
    dialogue = f"Dialogue: 0,{_fmt_ass_time(0)},{_fmt_ass_time(duration)},Commentary,,0,0,0,,{text}"
    return _INTRO_ASS_HEADER + dialogue + "\n"


def _ensure_sounds() -> bool:
    """Generate whoosh and impact WAV files into SOUNDS_DIR if they don't exist."""
    os.makedirs(SOUNDS_DIR, exist_ok=True)
    ok = True

    if not os.path.exists(_WHOOSH_PATH):
        # Sine sweep 2 kHz → 500 Hz with exponential amplitude decay
        r = subprocess.run([
            FFMPEG, "-y", "-f", "lavfi",
            "-i", "aevalsrc=0.25*sin(6.28*(2000*t-1500*t*t))*exp(-t*3):s=44100:d=0.6",
            "-af", "afade=t=in:st=0:d=0.02,afade=t=out:st=0.5:d=0.1,aformat=channel_layouts=stereo",
            _WHOOSH_PATH,
        ], capture_output=True)
        if r.returncode != 0:
            print("  ⚠ Could not generate whoosh SFX")
            ok = False

    if not os.path.exists(_IMPACT_PATH):
        # Low-frequency thump (80 Hz + 180 Hz harmonic, very fast decay)
        r = subprocess.run([
            FFMPEG, "-y", "-f", "lavfi",
            "-i", "aevalsrc=0.5*sin(6.28*80*t)*exp(-t*20)+0.2*sin(6.28*180*t)*exp(-t*30):s=44100:d=0.3",
            "-af", "afade=t=in:st=0:d=0.005,aformat=channel_layouts=stereo",
            _IMPACT_PATH,
        ], capture_output=True)
        if r.returncode != 0:
            print("  ⚠ Could not generate impact SFX")
            ok = False

    return ok


def _safe_name(text: str, max_len: int = 40) -> str:
    """Turn arbitrary text into a safe filename fragment."""
    keep = []
    for ch in text:
        if ch.isalnum() or ch in " -_":
            keep.append(ch)
    return "".join(keep).strip().replace(" ", "_")[:max_len]


def _detect_face_x(video_path: str, start: float, end: float) -> float:
    """
    Sample 8 frames from [start, end] and return the median face-centre X
    as a fraction of frame width (0.0–1.0).
    Falls back to 0.5 (centre crop) if OpenCV is unavailable or no face found.
    """
    if not _OPENCV:
        return 0.5

    # OpenCV 5 removed CascadeClassifier and the Haar cascade XML files.
    if not hasattr(_cv2, "CascadeClassifier") or not hasattr(_cv2, "data"):
        return 0.5
    cascade_path = getattr(_cv2.data, "haarcascades", "") + "haarcascade_frontalface_default.xml"
    if not cascade_path or not os.path.isfile(cascade_path):
        return 0.5

    cap = None
    try:
        cascade = _cv2.CascadeClassifier(cascade_path)
        if cascade.empty():
            return 0.5
        cap = _cv2.VideoCapture(video_path)
        fps = cap.get(_cv2.CAP_PROP_FPS) or 25.0
        total = int(cap.get(_cv2.CAP_PROP_FRAME_COUNT))
        frame_w = int(cap.get(_cv2.CAP_PROP_FRAME_WIDTH)) or 1

        start_f = int(start * fps)
        end_f = min(int(end * fps), max(total - 1, 0))
        n = 8
        samples = [
            int(start_f + (end_f - start_f) * i / max(n - 1, 1))
            for i in range(n)
        ]

        face_xs = []
        for fnum in samples:
            cap.set(_cv2.CAP_PROP_POS_FRAMES, fnum)
            ret, frame = cap.read()
            if not ret:
                continue
            gray = _cv2.cvtColor(frame, _cv2.COLOR_BGR2GRAY)
            faces = cascade.detectMultiScale(
                gray, scaleFactor=1.1, minNeighbors=5, minSize=(50, 50)
            )
            if len(faces):
                x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
                face_xs.append((x + w / 2) / frame_w)
    except Exception:
        return 0.5
    finally:
        if cap is not None:
            cap.release()

    if not face_xs:
        return 0.5

    face_xs.sort()
    mid = len(face_xs) // 2
    return face_xs[mid] if len(face_xs) % 2 else (face_xs[mid - 1] + face_xs[mid]) / 2


def _probe_duration(path: str) -> float:
    """Return a media file's duration in seconds by parsing ffmpeg's stderr.

    imageio_ffmpeg only bundles the ffmpeg binary (no ffprobe), so this reads
    the "Duration: HH:MM:SS.ss" line ffmpeg always prints for a valid input.
    """
    result = subprocess.run([FFMPEG, "-i", path], capture_output=True, text=True)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", result.stderr)
    if not m:
        raise RuntimeError(f"Could not determine duration of {path}")
    h, mnt, s = m.groups()
    return int(h) * 3600 + int(mnt) * 60 + float(s)


def _probe_fps(video_path: str) -> float:
    """Return the source video's frame rate, so a generated intro can match it exactly."""
    if _OPENCV:
        cap = _cv2.VideoCapture(video_path)
        fps = cap.get(_cv2.CAP_PROP_FPS) or 30.0
        cap.release()
        return fps
    return 30.0


def _bg_fg_filters(video_path: str, face_x: float) -> tuple[str, str]:
    """
    Shared background/foreground filter strings used by both the main clip
    and the commentary intro, so the intro's frozen frame lines up visually
    with how the clip itself will be cropped.

    bg = full-frame cover-scaled + blurred (fills the 9:16 canvas).
    fg = face-aware crop, scaled to fit, overlaid centred on the blurred bg.
    """
    bg_filter = (
        f"scale={OUT_WIDTH}:{OUT_HEIGHT}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={OUT_WIDTH}:{OUT_HEIGHT},"
        f"boxblur=20:5"
    )

    if _OPENCV:
        _cap = _cv2.VideoCapture(video_path)
        _vid_w = int(_cap.get(_cv2.CAP_PROP_FRAME_WIDTH))
        _vid_h = int(_cap.get(_cv2.CAP_PROP_FRAME_HEIGHT))
        _cap.release()

        _tight_w = (int(_vid_h * 9 / 16) // 2) * 2
        _crop_w = (min(int(_tight_w * FACE_CROP_EXPAND), _vid_w) // 2) * 2
        _crop_x = max(0, min(_vid_w - _crop_w, int(face_x * _vid_w - _crop_w / 2)))

        _sf = min(OUT_WIDTH / _crop_w, OUT_HEIGHT / _vid_h)
        _sw = (int(_crop_w * _sf) // 2) * 2
        _sh = (int(_vid_h * _sf) // 2) * 2

        fg_filter = f"crop={_crop_w}:ih:{_crop_x}:0,scale={_sw}:{_sh}:flags=lanczos"
    else:
        _er = 9 / 16 * FACE_CROP_EXPAND
        _ew = f"trunc(min(iw,ih*{_er})/2)*2"
        fg_filter = (
            f"crop={_ew}:ih:(iw-{_ew})/2:0,"
            f"scale={OUT_WIDTH}:{OUT_HEIGHT}:force_original_aspect_ratio=decrease:flags=lanczos"
        )

    return bg_filter, fg_filter


def cut_and_crop(
    video_path: str,
    start: float,
    end: float,
    output_path: str,
    ass_path: str | None = None,
    face_x: float = 0.5,
    emoji_overlays: list[dict] | None = None,
    channel: str = "podcast",
) -> str:
    """
    Cut [start, end] from video_path, center-crop to 9:16, save to output_path.

    If ass_path is given, burns in captions from that ASS subtitle file.

    Uses a single FFmpeg pass:
      1. Fast input seek (-ss before -i) lands on a keyframe near `start`
      2. -t limits duration
      3. crop= filter: full height, 9/16 * height wide, centered horizontally
      4. scale= to OUT_WIDTH x OUT_HEIGHT
      5. subtitles= burns ASS captions (title + word-by-word)
      6. libx264 + AAC re-encode for compatibility
    """
    duration = round(end - start, 3)
    if duration <= 0:
        raise ValueError(f"Invalid clip: start={start} >= end={end}")

    bg_filter, fg_filter = _bg_fg_filters(video_path, face_x)

    # Build filter_complex: split source → blur bg + crop fg → overlay centred.
    video_fc = (
        f"[0:v]split=2[bg_src][fg_src];"
        f"[bg_src]{bg_filter}[bg];"
        f"[fg_src]{fg_filter}[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2[ov]"
    )

    # One channel watermark in the top-left corner, clear of faces and captions.
    video_fc += ";" + _watermark_filter("ov", "wm", channel=channel)

    if ass_path:
        esc = ass_path.replace("\\", "\\\\").replace(":", "\\:")
        fonts_dir = resolve_fonts_dir().replace("\\", "\\\\").replace(":", "\\:")
        fonts_arg = f":fontsdir='{fonts_dir}'" if fonts_dir else ""
        video_fc += f";[wm]subtitles='{esc}'{fonts_arg}[vout]"
        v_map = "[vout]"
    else:
        v_map = "[wm]"

    sfx = os.path.exists(_WHOOSH_PATH) and os.path.exists(_IMPACT_PATH)
    extra_inputs: list[str] = []
    next_input = 3 if sfx else 1
    current_label = v_map.strip("[]")
    for overlay in emoji_overlays or []:
        png = overlay.get("path")
        if not png or not os.path.isfile(png):
            continue
        extra_inputs.extend(["-i", png])
        out_label = f"em{next_input}"
        enable = overlay.get("enable") or "1"
        video_fc += (
            f";[{current_label}][{next_input}:v]overlay="
            f"{int(overlay.get('x', 0))}:{int(overlay.get('y', 0))}:"
            f"enable='{enable}'[{out_label}]"
        )
        current_label = out_label
        next_input += 1
    v_map = f"[{current_label}]"

    if sfx:
        # Mix whoosh (t=0) and impact (t=80ms) at subtle levels under the voice.
        # normalize=0: direct sum so the main audio stays at full volume.
        audio_fc = (
            "[1:a]volume=0.12[w];"
            "[2:a]volume=0.15,adelay=80|80[im];"
            "[0:a][w][im]amix=inputs=3:duration=first:normalize=0[aout]"
        )
        cmd = [
            FFMPEG, "-y",
            "-ss", str(start), "-i", video_path,
            "-i", _WHOOSH_PATH,
            "-i", _IMPACT_PATH,
            *extra_inputs,
            "-t", str(duration),
            "-filter_complex", video_fc + ";" + audio_fc,
            "-map", v_map,
            "-map", "[aout]",
            *_video_encode_args(),
            *_audio_encode_args(),
            "-movflags", "+faststart",
            output_path,
        ]
    else:
        cmd = [
            FFMPEG, "-y",
            "-ss", str(start), "-i", video_path,
            *extra_inputs,
            "-t", str(duration),
            "-filter_complex", video_fc,
            "-map", v_map,
            "-map", "0:a",
            *_video_encode_args(),
            *_audio_encode_args(),
            "-movflags", "+faststart",
            output_path,
        ]

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"FFmpeg failed for clip {start}–{end}s:\n{result.stderr[-1000:]}"
        )
    return output_path


def _build_intro_clip(
    video_path: str,
    clip_start: float,
    audio_path: str,
    commentary_text: str,
    output_path: str,
    face_x: float = 0.5,
    channel: str = "podcast",
) -> str:
    """
    Render a short intro segment for TikTok clips: a frozen frame from the
    clip's start (cropped/blurred the same way the clip itself will be),
    the spoken commentary audio, the commentary burned in as centered text,
    and the brand watermark.

    Encoded with the same codec/resolution/fps as the main clip so it can be
    concatenated cleanly (see _concat_intro_and_clip).
    """
    audio_dur = _probe_duration(audio_path)
    intro_dur = round(audio_dur + 0.4, 2)  # small pad so speech doesn't get cut off
    fps = _probe_fps(video_path)

    fd, frame_path = tempfile.mkstemp(suffix=".png", prefix="contentos_introframe_")
    os.close(fd)
    fr = subprocess.run(
        [FFMPEG, "-y", "-ss", str(clip_start), "-i", video_path, "-vframes", "1", frame_path],
        capture_output=True, text=True,
    )
    if fr.returncode != 0 or not os.path.exists(frame_path) or os.path.getsize(frame_path) == 0:
        if os.path.exists(frame_path):
            os.unlink(frame_path)
        raise RuntimeError(f"FFmpeg failed extracting intro frame:\n{fr.stderr[-1000:]}")

    try:
        bg_filter, fg_filter = _bg_fg_filters(video_path, face_x)

        video_fc = (
            f"[0:v]split=2[bg_src][fg_src];"
            f"[bg_src]{bg_filter}[bg];"
            f"[fg_src]{fg_filter}[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2[ov]"
        )

        video_fc += ";" + _watermark_filter("ov", "wm", channel=channel)

        fd, ass_path = tempfile.mkstemp(suffix=".ass", prefix="contentos_intro_")
        with os.fdopen(fd, "w", encoding="utf-8") as af:
            af.write(_build_intro_ass(commentary_text, intro_dur))

        try:
            esc = ass_path.replace("\\", "\\\\").replace(":", "\\:")
            fonts_dir = resolve_fonts_dir().replace("\\", "\\\\").replace(":", "\\:")
            fonts_arg = f":fontsdir='{fonts_dir}'" if fonts_dir else ""
            video_fc += f";[wm]subtitles='{esc}'{fonts_arg}[vout]"

            cmd = [
                FFMPEG, "-y",
                "-loop", "1", "-i", frame_path,
                "-i", audio_path,
                "-t", str(intro_dur),
                "-r", str(fps),
                "-filter_complex", video_fc,
                "-map", "[vout]",
                "-map", "1:a",
                *_video_encode_args(),
                "-pix_fmt", "yuv420p",
                *_audio_encode_args(),
                "-ar", "44100",
                "-ac", "2",
                "-movflags", "+faststart",
                output_path,
            ]
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode != 0:
                raise RuntimeError(f"FFmpeg failed building intro:\n{result.stderr[-1000:]}")
        finally:
            if os.path.exists(ass_path):
                os.unlink(ass_path)
    finally:
        os.unlink(frame_path)

    return output_path


def _concat_intro_and_clip(intro_path: str, clip_path: str, output_path: str) -> str:
    """
    Prepend intro_path onto clip_path. Both are encoded with identical codec
    params, so a fast stream-copy concat is tried first; falls back to a
    re-encoding concat filter if stream-copy ever produces a bad file (e.g.
    an unexpected param mismatch).
    """
    fd, list_path = tempfile.mkstemp(suffix=".txt", prefix="contentos_concat_")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(f"file '{intro_path}'\nfile '{clip_path}'\n")

    try:
        cmd = [FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", list_path, "-c", "copy", output_path]
        result = subprocess.run(cmd, capture_output=True, text=True)
    finally:
        os.unlink(list_path)

    if result.returncode != 0 or not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
        cmd = [
            FFMPEG, "-y",
            "-i", intro_path, "-i", clip_path,
            "-filter_complex", "[0:v][0:a][1:v][1:a]concat=n=2:v=1:a=1[v][a]",
            "-map", "[v]", "-map", "[a]",
            *_video_encode_args(),
            *_audio_encode_args(),
            "-movflags", "+faststart",
            output_path,
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"FFmpeg failed concatenating intro+clip:\n{result.stderr[-1000:]}")

    return output_path


def _generate_thumbnail(clip_path: str, name_hint: str | None = None) -> None:
    """Extract a frame at 1 s from the finished clip and save as JPG for the dashboard.

    name_hint overrides the filename stem used for the thumbnail — needed when
    clip_path is a temporary pre-intro file whose name won't match the final
    published clip filename the dashboard looks up.
    """
    try:
        os.makedirs(THUMBNAILS_DIR, exist_ok=True)
        stem = os.path.splitext(name_hint or os.path.basename(clip_path))[0]
        thumb_path = os.path.join(THUMBNAILS_DIR, f"{stem}.jpg")
        cmd = [
            FFMPEG, "-y",
            "-ss", "00:00:01",
            "-i", clip_path,
            "-vframes", "1",
            "-q:v", "3",
            thumb_path,
        ]
        subprocess.run(cmd, capture_output=True, check=False)
    except Exception:
        pass  # thumbnails are optional — never break clip production


def process_clips(
    video_path: str,
    clips_json_path: str,
    transcript_path: str | None = None,
    channel: str = "podcast",
    clip_label: str = "clip",
    skip_captions: bool = False,
) -> list[str]:
    """
    Read clips JSON and produce cropped MP4s in clips/<channel>/.

    If transcript_path is given, burns CapCut-style word-by-word captions
    and a bold hook title onto every clip using WhisperX word timestamps.

    clip_label distinguishes output filenames when multiple clip sets are cut
    from the same video (e.g. "clip" for short viral clips vs "tiktok" for the
    ~62s TikTok-length pass) so they don't collide or get mixed up.

    Returns list of output file paths.
    """
    _ensure_sounds()

    with open(clips_json_path, "r", encoding="utf-8") as f:
        clips = json.load(f)

    if not clips:
        print("No clips to process.")
        return []

    # Load word timestamps from the WhisperX transcript for caption burn-in.
    transcript_words: list[dict] = []
    if transcript_path and os.path.exists(transcript_path):
        with open(transcript_path, "r", encoding="utf-8") as f:
            transcript_words = _extract_words(json.load(f))
        print(f"  Loaded {len(transcript_words)} word timestamps for captions.")

    default_channel = channel
    out_dir = clips_dir_for(default_channel)
    os.makedirs(out_dir, exist_ok=True)

    from disk_guard import ensure_free_space, render_headroom_bytes
    clip_floor = int(os.environ.get("DISK_CLIP_MIN_FREE_BYTES", str(96 * 1024 * 1024)))
    ensure_free_space(out_dir, max(clip_floor, min(render_headroom_bytes(), clip_floor * 2)), "render clips")

    video_stem = os.path.splitext(os.path.basename(video_path))[0]
    output_paths = []

    for i, clip in enumerate(clips, 1):
        start = float(clip["start"])
        end = float(clip["end"])
        title = clip.get("title", "")
        reason = clip.get("reason", "")
        reason_slug = _safe_name(reason) if reason else f"clip{i}"

        clip_channel = clip.get("channel") or default_channel
        clip_out_dir = clips_dir_for(clip_channel)
        os.makedirs(clip_out_dir, exist_ok=True)
        filename = f"{_safe_name(video_stem)}_{clip_label}{i:02d}_{reason_slug}.mp4"
        out_path = os.path.join(clip_out_dir, filename)

        dur = end - start
        ensure_free_space(clip_out_dir, clip_floor, "render the next clip")
        face_x = _detect_face_x(video_path, start, end)
        face_note = f"face @ {face_x:.0%}" if face_x != 0.5 else "centre crop"
        print(f"  [{i}/{len(clips)}] {start:.1f}s – {end:.1f}s ({dur:.1f}s) [{face_note}] → {filename}")

        # Write a per-clip ASS subtitle file whenever we have captions or a title.
        ass_path = None
        clip_skip = skip_captions or bool(clip.get("skipCaptions") or clip.get("skip_captions"))
        if transcript_words or title:
            ass_content = _build_ass(
                transcript_words, title, start, end, skip_captions=clip_skip,
            )
            fd, ass_path = tempfile.mkstemp(suffix=".ass", prefix=f"contentos_clip{i:02d}_")
            with os.fdopen(fd, "w", encoding="utf-8") as af:
                af.write(ass_content)

        emoji_overlays = []
        emoji_pngs = []
        emoji = _first_emoji(title)
        if emoji:
            fd, hook_png = tempfile.mkstemp(suffix=".png", prefix=f"contentos_emoji{i:02d}_")
            os.close(fd)
            if render_emoji_png(emoji, hook_png, pixel_size=84):
                emoji_pngs.append(hook_png)
                hook_end = min(end - start, HOOK_TITLE_SECONDS)
                emoji_overlays.append({
                    "path": hook_png,
                    "x": 860,
                    "y": 430,
                    "enable": f"lt(t,{hook_end:.3f})",
                })
                keyword_windows = [] if clip_skip else keyword_highlight_windows(
                    transcript_words, title, start, end,
                )
                if keyword_windows:
                    fd, key_png = tempfile.mkstemp(suffix=".png", prefix=f"contentos_keymoji{i:02d}_")
                    os.close(fd)
                    if render_emoji_png(emoji, key_png, pixel_size=56):
                        emoji_pngs.append(key_png)
                        emoji_overlays.append({
                            "path": key_png,
                            "x": 980,
                            "y": 1680,
                            "enable": _overlay_enable(keyword_windows),
                        })
            elif os.path.exists(hook_png):
                os.unlink(hook_png)

        # TikTok clips optionally get a spoken-commentary intro prepended (see
        # commentary.py) — gated to this clip_label so YouTube/Instagram clips
        # are unaffected. Cut the main clip to a temp path first so the intro
        # can be spliced in front of it before it lands at its final filename.
        commentary_text = clip.get("commentary_text")
        commentary_audio = clip.get("commentary_audio_path")
        add_intro = (
            clip_label == "tiktok" and commentary_text and commentary_audio
            and os.path.exists(commentary_audio)
        )

        raw_path = out_path
        intro_path = None
        if add_intro:
            fd, raw_path = tempfile.mkstemp(suffix=".mp4", prefix=f"contentos_rawclip{i:02d}_")
            os.close(fd)

        try:
            cut_and_crop(
                video_path, start, end, raw_path, ass_path=ass_path, face_x=face_x,
                emoji_overlays=emoji_overlays, channel=clip_channel,
            )
            _generate_thumbnail(raw_path, name_hint=filename)

            if add_intro:
                try:
                    fd, intro_path = tempfile.mkstemp(suffix=".mp4", prefix=f"contentos_intro{i:02d}_")
                    os.close(fd)
                    _build_intro_clip(
                        video_path, start, commentary_audio, commentary_text, intro_path, face_x=face_x,
                        channel=clip_channel,
                    )
                    _concat_intro_and_clip(intro_path, raw_path, out_path)
                    print(f"    ✓ Added commentary intro: \"{commentary_text[:60]}\"")
                except (RuntimeError, ValueError) as e:
                    print(f"    ⚠ Intro generation failed ({e}) — using clip without intro")
                    os.replace(raw_path, out_path)

            size_mb = os.path.getsize(out_path) / (1024 * 1024)
            print(f"    ✓ Saved ({size_mb:.1f} MB)")
            output_paths.append(out_path)
        except (RuntimeError, ValueError) as e:
            print(f"    ✗ Failed: {e}")
        finally:
            if ass_path and os.path.exists(ass_path):
                os.unlink(ass_path)
            for png in emoji_pngs:
                if png and os.path.exists(png):
                    os.unlink(png)
            if intro_path and os.path.exists(intro_path):
                os.unlink(intro_path)
            if add_intro and os.path.exists(raw_path) and raw_path != out_path:
                os.unlink(raw_path)
            if commentary_audio and os.path.exists(commentary_audio):
                os.unlink(commentary_audio)

    return output_paths


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python clipper.py <video.mp4> <clips.json> [--channel podcast|minddecoded|founders]")
        print("  Outputs vertical MP4s to clips/<channel>/.")
        sys.exit(1)

    video = sys.argv[1]
    clips_json = sys.argv[2]
    cli_channel = "podcast"
    if "--channel" in sys.argv:
        idx = sys.argv.index("--channel")
        if idx + 1 < len(sys.argv):
            cli_channel = sys.argv[idx + 1]
    skip_captions = "--skip-captions" in sys.argv

    if not os.path.exists(video):
        print(f"Error: video not found: {video}")
        sys.exit(1)
    if not os.path.exists(clips_json):
        print(f"Error: clips JSON not found: {clips_json}")
        sys.exit(1)

    print(f"Processing clips from: {os.path.basename(video)}")
    paths = process_clips(video, clips_json, channel=cli_channel, skip_captions=skip_captions)

    if paths:
        print(f"\n✓ {len(paths)} clip(s) saved to: {clips_dir_for(cli_channel)}")
        for p in paths:
            print(f"  {os.path.basename(p)}")
    else:
        print("No clips were produced.")

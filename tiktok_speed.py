#!/usr/bin/env python3
"""
TikTok-only IShowSpeed clip pipeline for @yteditsss_.

Discovers finished videos on Speed's own YouTube channels, picks 15–35s
moments from heatmap/chapters/captions, downloads only those short
sections, and renders vertical clips in the account's title-box style.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from json_io import atomic_write_json, load_json
from paths import clips_base_dir, data_dir, downloads_dir, ffmpeg_bin, resolve_font_path, resolve_fonts_dir
from tiktok_logic import (
    CLIP_MAX_SECONDS,
    CLIP_MIN_SECONDS,
    MAX_FINISHED_CLIPS,
    SPEED_CHANNELS,
    TIKTOK_CHANNEL,
    can_start_tiktok_work,
    chapter_title_for_window,
    is_speed_channel_id,
    london_now,
    moment_is_visually_strong,
    next_tiktok_slot,
    pick_moments,
    playful_title,
    section_download_bounds,
    section_is_weak,
    tiktok_caption,
    tiktok_channel_enabled,
    video_is_finished,
    window_caption_text,
)

FFMPEG = ffmpeg_bin()
STATE_NAME = "tiktok-state.json"


def _tiktok_downloads() -> Path:
    path = Path(downloads_dir()) / "tiktok"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _tiktok_clips() -> Path:
    path = Path(clips_base_dir()) / TIKTOK_CHANNEL
    path.mkdir(parents=True, exist_ok=True)
    return path


def _state_path() -> Path:
    return Path(data_dir()) / STATE_NAME


def load_state() -> dict:
    state = load_json(str(_state_path()), {})
    if not isinstance(state, dict):
        state = {}
    state.setdefault("processedVideoIds", [])
    state.setdefault("warmupStartedAt", None)
    return state


def save_state(state: dict) -> None:
    atomic_write_json(str(_state_path()), state)


def ensure_warmup_started(state: dict | None = None) -> dict:
    state = state or load_state()
    if not state.get("warmupStartedAt"):
        state["warmupStartedAt"] = london_now().isoformat()
        save_state(state)
    return state


def _ydl_base_opts() -> dict:
    from downloader import _configure_ytdlp_plugins, _ydl_opts

    _configure_ytdlp_plugins()
    opts = _ydl_opts()
    opts["quiet"] = True
    opts["no_warnings"] = True
    opts["skip_download"] = True
    return opts


def _extract_info(url: str, extra: dict | None = None) -> dict:
    import yt_dlp

    opts = _ydl_base_opts()
    if extra:
        opts.update(extra)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=False) or {}
    except Exception as first_exc:
        # One alternate client is enough. Extra retries just repeat the bot check.
        retry = dict(opts)
        retry["extractor_args"] = {"youtube": {"player_client": ["android"]}}
        try:
            with yt_dlp.YoutubeDL(retry) as ydl:
                return ydl.extract_info(url, download=False) or {}
        except Exception:
            raise first_exc


def discover_recent_videos(limit_per_channel: int = 8) -> list[dict]:
    found = []
    seen = set()
    for channel in SPEED_CHANNELS:
        for tab in ("videos", "streams"):
            url = f"https://www.youtube.com/channel/{channel['channel_id']}/{tab}"
            try:
                info = _extract_info(url, {"extract_flat": "in_playlist", "playlistend": limit_per_channel})
            except Exception as exc:
                message = str(exc)
                if "does not have a" in message and "tab" in message:
                    continue
                print(f"[tiktok] Could not list {channel['handle']} {tab}: {exc}")
                continue
            for entry in info.get("entries") or []:
                video_id = entry.get("id")
                if not video_id or video_id in seen:
                    continue
                channel_id = entry.get("channel_id") or entry.get("playlist_channel_id") or channel["channel_id"]
                if not is_speed_channel_id(channel_id) and channel_id != channel["channel_id"]:
                    continue
                live = (entry.get("live_status") or "").lower()
                if live in ("is_live", "is_upcoming"):
                    continue
                seen.add(video_id)
                found.append({
                    "id": video_id,
                    "url": f"https://www.youtube.com/watch?v={video_id}",
                    "title": entry.get("title") or "",
                    "channel_id": channel["channel_id"],
                    "channel": channel["handle"],
                })
    return found


def _parse_caption_cues(raw: str) -> list[dict]:
    cues = []
    if not raw:
        return cues
    blocks = re.split(r"\n\s*\n", raw.replace("\r\n", "\n"))
    stamp = re.compile(
        r"(?:(\d+):)?(\d+):(\d+)[\.,](\d+)\s+-->\s+(?:(\d+):)?(\d+):(\d+)[\.,](\d+)"
    )
    for block in blocks:
        match = stamp.search(block)
        if not match:
            continue
        def _secs(h, m, s, ms):
            return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms[:3].ljust(3, "0")) / 1000
        start = _secs(*match.group(1, 2, 3, 4))
        end = _secs(*match.group(5, 6, 7, 8))
        text = stamp.sub("", block)
        text = re.sub(r"<[^>]+>", "", text)
        text = re.sub(r"^\d+\s*", "", text, flags=re.M).strip()
        if text:
            cues.append({"start": start, "end": end, "text": text})
    return cues


def fetch_captions(info: dict) -> list[dict]:
    tracks = []
    for bucket in (info.get("subtitles") or {}, info.get("automatic_captions") or {}):
        for lang in ("en", "en-US", "en-GB", "en-orig"):
            if lang in bucket:
                tracks.extend(bucket[lang])
                break
    url = None
    for track in tracks:
        if track.get("ext") in ("vtt", "srv3", "json3", "ttml") and track.get("url"):
            url = track["url"]
            if track.get("ext") == "vtt":
                break
    if not url:
        return []
    body = ""
    last_error = None
    try:
        import requests
        for attempt in range(3):
            try:
                response = requests.get(url, timeout=30)
                if response.status_code == 429:
                    last_error = f"429 Too Many Requests (attempt {attempt + 1})"
                    time.sleep(1.5 * (attempt + 1))
                    continue
                response.raise_for_status()
                body = response.text
                last_error = None
                break
            except Exception as exc:
                last_error = str(exc)
                if "429" in last_error:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                break
    except Exception as exc:
        last_error = str(exc)
    if last_error or not body:
        print(f"[tiktok] Caption download failed: {last_error or 'empty caption body'}")
        return []
    if body.lstrip().startswith("{"):
        try:
            payload = json.loads(body)
            cues = []
            for event in payload.get("events") or []:
                segs = event.get("segs") or []
                text = "".join(seg.get("utf8", "") for seg in segs).strip()
                if not text:
                    continue
                start = float(event.get("tStartMs", 0)) / 1000
                dur = float(event.get("dDurationMs", 0)) / 1000
                cues.append({"start": start, "end": start + dur, "text": text})
            return cues
        except Exception:
            return []
    return _parse_caption_cues(body)


def inspect_video(url: str) -> dict:
    info = _extract_info(url, {"skip_download": True})
    channel_id = info.get("channel_id") or info.get("uploader_id")
    if not is_speed_channel_id(channel_id):
        raise RuntimeError(f"refusing non-Speed channel {channel_id}")
    if not video_is_finished(info):
        raise RuntimeError("video is live, upcoming, or too short")
    captions = fetch_captions(info)
    return {
        "info": info,
        "duration": float(info.get("duration") or 0),
        "heatmap": info.get("heatmap") or [],
        "chapters": info.get("chapters") or [],
        "captions": captions,
        "title": info.get("title") or "",
        "channel_id": channel_id,
    }


def transcribe_section(section_path: str, offset: float) -> list[dict]:
    """Transcribe a short downloaded section with the existing faster-whisper setup."""
    from transcriber import load_transcript, transcribe

    model_size = os.environ.get("TIKTOK_WHISPER_MODEL", os.environ.get("WHISPER_MODEL", "base")).strip() or "base"
    transcript_path = transcribe(section_path, model_size=model_size)
    transcript = load_transcript(transcript_path)
    cues = []
    for seg in transcript.get("segments") or []:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        cues.append({
            "start": float(seg.get("start") or 0) + offset,
            "end": float(seg.get("end") or 0) + offset,
            "text": text,
        })
    for sidecar in (
        transcript_path,
        os.path.splitext(section_path)[0] + ".transcript.partial.json",
    ):
        if sidecar and os.path.isfile(sidecar):
            try:
                os.unlink(sidecar)
            except OSError:
                pass
    return cues


def captions_for_section(
    youtube_cues: list[dict],
    section_path: str,
    clip_start: float,
    clip_end: float,
    section_offset: float,
) -> list[dict]:
    window_text = window_caption_text(youtube_cues, clip_start, clip_end)
    if window_text and not section_is_weak(window_text):
        return youtube_cues
    print("[tiktok] YouTube captions missing or too thin — transcribing the downloaded section")
    try:
        local_cues = transcribe_section(section_path, section_offset)
    except Exception as exc:
        print(f"[tiktok] Local transcription failed: {exc}")
        return youtube_cues
    return local_cues or youtube_cues


def download_section(url: str, start: float, end: float, dest_dir: Path) -> str:
    import yt_dlp
    from downloader import _configure_ytdlp_plugins, _ydl_opts
    from disk_guard import ensure_free_space

    _configure_ytdlp_plugins()
    dest_dir.mkdir(parents=True, exist_ok=True)
    ensure_free_space(str(dest_dir), 80 * 1024 * 1024, "download a short TikTok section")
    outtmpl = str(dest_dir / "section_%(id)s.%(ext)s")
    opts = _ydl_opts("best[height<=720][ext=mp4]/best[height<=720]/best")
    opts.update({
        "outtmpl": outtmpl,
        "quiet": True,
        "download_ranges": yt_dlp.utils.download_range_func(None, [(start, end)]),
        "force_keyframes_at_cuts": True,
        "skip_download": False,
    })
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        filename = ydl.prepare_filename(info)
    if not filename.endswith(".mp4"):
        candidate = os.path.splitext(filename)[0] + ".mp4"
        if os.path.exists(candidate):
            filename = candidate
    if not os.path.exists(filename):
        matches = list(dest_dir.glob("section_*.*"))
        if not matches:
            raise FileNotFoundError("section download produced no file")
        filename = str(matches[0])
    size = os.path.getsize(filename)
    if size > 90 * 1024 * 1024:
        os.unlink(filename)
        raise RuntimeError(f"section download was {size} bytes — refusing oversized file")
    return filename


def _ass_time(seconds: float) -> str:
    cs = int(round(max(0.0, seconds) * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _escape_ass(text: str) -> str:
    return (text or "").replace("\\", "").replace("{", "").replace("}", "")


def _caption_words(cues: list[dict], clip_start: float, clip_end: float) -> list[dict]:
    words = []
    for cue in cues:
        if cue["end"] <= clip_start or cue["start"] >= clip_end:
            continue
        tokens = [tok for tok in re.findall(r"[A-Za-z0-9']+|[^A-Za-z0-9'\s]", cue["text"]) if tok.strip()]
        if not tokens:
            continue
        span = max(0.2, min(cue["end"], clip_end) - max(cue["start"], clip_start))
        step = span / len(tokens)
        base = max(cue["start"], clip_start)
        for i, tok in enumerate(tokens):
            words.append({
                "word": tok,
                "start": base + i * step - clip_start,
                "end": base + (i + 1) * step - clip_start,
            })
    return words


def _wrap_caption(text: str, width: int = 22) -> str:
    words = (text or "").split()
    if not words:
        return ""
    lines = []
    current = words[0]
    for word in words[1:]:
        if len(current) + 1 + len(word) <= width:
            current += " " + word
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return "\\N".join(_escape_ass(line) for line in lines[:3])


def build_tiktok_ass(words: list[dict], duration: float, cues: list[dict] | None = None, clip_start: float = 0.0, clip_end: float | None = None) -> str:
    font = resolve_font_path()
    font_name = "Liberation Sans" if "liberation" in font.lower() else "DejaVu Sans"
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{font_name},72,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,1,0,1,7,0,2,70,70,430,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = [header.rstrip()]
    if cues:
        clip_end = duration if clip_end is None else clip_end
        for cue in cues:
            if cue["end"] <= clip_start or cue["start"] >= clip_end:
                continue
            start = max(0.0, float(cue["start"]) - clip_start)
            end = min(duration, float(cue["end"]) - clip_start)
            text = _wrap_caption(str(cue.get("text") or ""))
            if end <= start or not text:
                continue
            events.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Caption,,0,0,0,,{text}")
        return "\n".join(events) + "\n"

    groups = [words[i:i + 4] for i in range(0, len(words), 4)]
    for group in groups:
        start = group[0]["start"]
        end = min(duration, group[-1]["end"])
        if end <= start:
            continue
        text = " ".join(_escape_ass(w["word"]) for w in group)
        events.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Caption,,0,0,0,,{text}")
    return "\n".join(events) + "\n"


def _drawtext_escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


# TikTok overlays the For You header near the top and the caption/music
# controls near the bottom. Keep the title and subtitles inside that band.
TITLE_TOP_PX = 250
CAPTION_MARGIN_V = 430


def _split_title_emojis(title: str) -> tuple[str, list[str]]:
    emojis = [ch for ch in title if ord(ch) > 127 and not ch.isspace()][:2]
    text = "".join(ch for ch in title if ord(ch) < 128).strip()
    return text, emojis


def render_title_banner(title: str, out_path: str) -> str:
    """Draw a white title box with colour emoji inside the box, not over the words."""
    from PIL import Image, ImageDraw, ImageFont
    from clipper import render_emoji_png

    text, emojis = _split_title_emojis(title)
    font = ImageFont.truetype(resolve_font_path(), 46)
    dummy = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    draw = ImageDraw.Draw(dummy)
    bbox = draw.textbbox((0, 0), text or " ", font=font)
    text_w = max(1, bbox[2] - bbox[0])
    text_h = max(1, bbox[3] - bbox[1])
    emoji_imgs = []
    for emoji in emojis:
        fd, png = tempfile.mkstemp(suffix=".png", prefix="contentos_tiktok_emoji_")
        os.close(fd)
        if render_emoji_png(emoji, png, pixel_size=58):
            emoji_imgs.append(Image.open(png).convert("RGBA"))
        if os.path.exists(png):
            os.unlink(png)
    gap = 10
    emoji_w = sum(im.width for im in emoji_imgs) + gap * len(emoji_imgs)
    pad_x, pad_y = 22, 14
    box_w = min(980, text_w + emoji_w + pad_x * 2)
    box_h = max(text_h, max((im.height for im in emoji_imgs), default=0)) + pad_y * 2
    canvas = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((0, 0, box_w - 1, box_h - 1), radius=16, fill=(255, 255, 255, 255))
    text_x = pad_x
    text_y = (box_h - text_h) // 2 - bbox[1]
    draw.text((text_x, text_y), text, font=font, fill=(0, 0, 0, 255))
    cursor = text_x + text_w + gap
    for im in emoji_imgs:
        canvas.paste(im, (cursor, (box_h - im.height) // 2), im)
        cursor += im.width + gap
    canvas.save(out_path)
    return out_path


def face_crop_filter(video_path: str, face_x: float) -> str:
    """Crop a 9:16 window around the detected face, then scale to 1080x1920."""
    try:
        import cv2
        cap = cv2.VideoCapture(video_path)
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        cap.release()
    except Exception:
        width = height = 0
    if width <= 0 or height <= 0:
        return "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920"
    crop_w = min(width, max(2, int(height * 9 / 16) // 2 * 2))
    crop_x = int(face_x * width - crop_w / 2)
    crop_x = max(0, min(width - crop_w, crop_x))
    crop_x -= crop_x % 2
    return f"crop={crop_w}:{height}:{crop_x}:0,scale=1080:1920:flags=lanczos"


def render_tiktok_clip(
    section_path: str,
    output_path: str,
    title: str,
    cues: list[dict],
    clip_start: float,
    clip_end: float,
    section_offset: float,
) -> str:
    from clipper import _detect_face_x

    duration = max(CLIP_MIN_SECONDS, min(CLIP_MAX_SECONDS, clip_end - clip_start))
    local_start = max(0.0, clip_start - section_offset)
    face_x = _detect_face_x(section_path, local_start, local_start + duration)
    words = _caption_words(cues, clip_start, clip_end)
    fd, ass_path = tempfile.mkstemp(suffix=".ass", prefix="contentos_tiktok_")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(build_tiktok_ass(words, duration, cues=cues, clip_start=clip_start, clip_end=clip_end))

    fd, banner_path = tempfile.mkstemp(suffix=".png", prefix="contentos_tiktok_title_")
    os.close(fd)
    render_title_banner(title, banner_path)
    fonts_dir = resolve_fonts_dir().replace("\\", "\\\\").replace(":", "\\:")
    ass_esc = ass_path.replace("\\", "\\\\").replace(":", "\\:")
    crop = face_crop_filter(section_path, face_x)

    vf = (
        f"[0:v]{crop},subtitles='{ass_esc}':fontsdir='{fonts_dir}'[cap];"
        f"[cap][1:v]overlay=(W-w)/2:{TITLE_TOP_PX}[vout]"
    )

    cmd = [
        FFMPEG, "-y",
        "-ss", f"{local_start:.2f}",
        "-i", section_path,
        "-i", banner_path,
        "-t", f"{duration:.2f}",
        "-filter_complex", vf,
        "-map", "[vout]",
        "-map", "0:a?",
        "-c:v", "libx264", "-preset", "fast", "-crf", os.environ.get("CLIP_CRF", "26"),
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart",
        output_path,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(result.stderr[-800:])
    finally:
        if os.path.exists(ass_path):
            os.unlink(ass_path)
        if os.path.exists(banner_path):
            os.unlink(banner_path)
    return output_path


def _schedule_path() -> Path:
    return Path(data_dir()) / "schedule.json"


def load_schedule() -> dict:
    data = load_json(str(_schedule_path()), {})
    return data if isinstance(data, dict) else {}


def save_schedule(schedule: dict) -> None:
    atomic_write_json(str(_schedule_path()), schedule)


def finished_unposted_count(schedule: dict | None = None) -> int:
    schedule = schedule if schedule is not None else load_schedule()
    count = 0
    clips = _tiktok_clips()
    for path in clips.glob("*.mp4"):
        entry = schedule.get(path.name) or {}
        if entry.get("status") == "done":
            continue
        count += 1
    return count


def tiktok_bytes_on_disk() -> int:
    total = 0
    for folder in (_tiktok_clips(), _tiktok_downloads()):
        if not folder.exists():
            continue
        for path in folder.rglob("*"):
            if path.is_file():
                total += path.stat().st_size
    return total


def disk_allows_work(*, sample: bool = False) -> tuple[bool, str]:
    """TikTok work uses the small-channel floors, not the 1.5 GiB YouTube pause.

    Sample generation is allowed while a podcast download has pushed free space
    under the YouTube threshold, as long as ~230 MB peak and the 256 MB safety
    floor still hold.
    """
    from disk_guard import free_bytes

    return can_start_tiktok_work(
        free_bytes=free_bytes(str(data_dir())),
        tiktok_bytes=tiktok_bytes_on_disk(),
        finished_unposted=finished_unposted_count(),
    )


def _safe_stem(text: str) -> str:
    keep = [ch if ch.isalnum() or ch in "-_" else "_" for ch in text]
    return "".join(keep).strip("_")[:40] or "speed"


def process_video(url: str, *, sample: bool = False, max_clips: int = 2) -> list[str]:
    ok, reason = disk_allows_work(sample=sample)
    if not ok:
        raise RuntimeError(f"CONTENTOS_STORAGE_PAUSE: {reason}")

    meta = inspect_video(url)
    moments = pick_moments(
        duration=meta["duration"],
        heatmap=meta["heatmap"],
        chapters=meta["chapters"],
        captions=meta["captions"],
        limit=max(max_clips * 3, max_clips),
    )
    if not moments:
        print("[tiktok] No usable moments found")
        return []

    state = ensure_warmup_started()
    schedule = load_schedule()
    outputs = []
    used_titles: set[str] = set()
    work_dir = _tiktok_downloads()
    clip_dir = _tiktok_clips()

    for index, moment in enumerate(moments, 1):
        if len(outputs) >= max_clips:
            break
        if not sample and finished_unposted_count(schedule) >= MAX_FINISHED_CLIPS:
            print("[tiktok] Holding at 10 finished clips")
            break
        ok, reason = disk_allows_work(sample=sample)
        if not ok:
            print(f"[tiktok] Stopping before next clip: {reason}")
            break

        start, end = moment["start"], moment["end"]
        dl_start, dl_end = section_download_bounds(start, end, meta["duration"])
        section_path = None
        try:
            print(f"[tiktok] Downloading section {dl_start:.1f}-{dl_end:.1f}s only")
            section_path = download_section(url, dl_start, dl_end, work_dir)
            cues = captions_for_section(meta["captions"], section_path, start, end, dl_start)
            window_text = window_caption_text(cues, start, end)
            if section_is_weak(window_text) and not moment_is_visually_strong(moment):
                print(f"[tiktok] Skipping weak section {start:.1f}-{end:.1f}s ({window_text[:40]!r})")
                continue
            title = playful_title(
                window_text,
                index=len(outputs),
                video_title=meta.get("title") or "",
                chapter_title=chapter_title_for_window(meta.get("chapters"), start, end),
                used=used_titles,
            )
            used_titles.add(title)
            filename = f"{_safe_stem(meta['title'])}_{meta['info'].get('id', 'vid')}_tt{len(outputs) + 1:02d}.mp4"
            out_path = str(clip_dir / filename)
            render_tiktok_clip(
                section_path, out_path, title, cues, start, end, dl_start,
            )
            slot = next_tiktok_slot(schedule, started_at=state["warmupStartedAt"])
            schedule[filename] = {
                "scheduledAt": slot.isoformat(),
                "title": title,
                "description": tiktok_caption(title),
                "status": "sample" if sample else "pending",
                "channel": TIKTOK_CHANNEL,
                "platform": "tiktok",
                "sourceUrl": url,
                "sourceVideoId": meta["info"].get("id"),
                "sourceTitle": meta.get("title") or "",
                "clipStart": start,
                "clipEnd": end,
                "visibility": "public",
            }
            save_schedule(schedule)
            outputs.append(out_path)
            print(f"[tiktok] Ready: {filename} — {title}")
        finally:
            if section_path and os.path.exists(section_path):
                os.unlink(section_path)
            for leftover in work_dir.glob("section_*"):
                try:
                    leftover.unlink()
                except OSError:
                    pass

    video_id = meta["info"].get("id")
    if video_id and video_id not in state["processedVideoIds"]:
        state["processedVideoIds"].append(video_id)
        save_state(state)
    return outputs


def generate_samples(count: int = 3) -> list[str]:
    videos = discover_recent_videos(limit_per_channel=6)
    outputs: list[str] = []
    for video in videos:
        if len(outputs) >= count:
            break
        try:
            made = process_video(video["url"], sample=True, max_clips=1)
            outputs.extend(made)
        except Exception as exc:
            print(f"[tiktok] Sample skipped {video['id']}: {exc}")
    return outputs[:count]


def discover_and_enqueue_candidates() -> list[dict]:
    state = load_state()
    processed = set(state.get("processedVideoIds") or [])
    return [row for row in discover_recent_videos() if row["id"] not in processed]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url")
    parser.add_argument("--samples", type=int, default=0)
    parser.add_argument("--discover", action="store_true")
    parser.add_argument("--channel", default=TIKTOK_CHANNEL)
    args = parser.parse_args(argv)

    if args.samples:
        paths = generate_samples(args.samples)
        schedule = load_schedule()
        samples = []
        for path in paths:
            entry = schedule.get(os.path.basename(path), {})
            samples.append({
                "path": path,
                "title": entry.get("title"),
                "caption": entry.get("description"),
                "sourceUrl": entry.get("sourceUrl"),
                "sourceTitle": entry.get("sourceTitle"),
                "clipStart": entry.get("clipStart"),
                "clipEnd": entry.get("clipEnd"),
            })
        print(json.dumps({"ok": True, "samples": samples, "posted": False}))
        return 0 if paths else 1

    if args.discover:
        print(json.dumps({"ok": True, "videos": discover_and_enqueue_candidates()}))
        return 0

    if not args.url:
        parser.error("--url, --samples, or --discover is required")

    if not tiktok_channel_enabled() and os.environ.get("TIKTOK_ALLOW_MANUAL") != "1":
        # Queue jobs still run when the worker passes TIKTOK_ALLOW_MANUAL=1.
        pass

    paths = process_video(args.url, sample=False, max_clips=2)
    print(json.dumps({"ok": True, "clips": paths}))
    return 0 if paths else 1


if __name__ == "__main__":
    sys.exit(main())

"""
Step 2 — Transcribe a video file.
Prefers WhisperX when installed; otherwise uses faster-whisper on CPU.
Long episodes are decoded and transcribed in overlapping chunks so a 2–3 hour
podcast never has to hold the full waveform in memory.
Produces a JSON file with word-level timestamps next to the video file.
"""

from __future__ import annotations

import gc
import json
import os
import re
import subprocess
import sys
import tempfile

from json_io import atomic_write_json, load_json
from paths import ffmpeg_bin

_ffmpeg = ffmpeg_bin()
_ffmpeg_dir = os.path.dirname(_ffmpeg) if os.path.isfile(_ffmpeg) else ""
if _ffmpeg_dir:
    os.environ["PATH"] = _ffmpeg_dir + os.pathsep + os.environ.get("PATH", "")

DEFAULT_CHUNK_SECONDS = 12 * 60
DEFAULT_OVERLAP_SECONDS = 8.0
SAMPLE_RATE = 16000


def _positive_float_env(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def chunk_seconds() -> float:
    return _positive_float_env("TRANSCRIBE_CHUNK_SECONDS", float(DEFAULT_CHUNK_SECONDS))


def overlap_seconds() -> float:
    return _positive_float_env("TRANSCRIBE_CHUNK_OVERLAP", DEFAULT_OVERLAP_SECONDS)


def _backend() -> str:
    forced = os.environ.get("TRANSCRIBER", "").strip().lower()
    if forced in ("whisperx", "faster-whisper", "faster_whisper"):
        return "whisperx" if forced == "whisperx" else "faster-whisper"
    try:
        import whisperx  # noqa: F401

        return "whisperx"
    except ImportError:
        return "faster-whisper"


def _rss_mb() -> float | None:
    try:
        with open("/proc/self/status", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        return None
    return None


def probe_duration(media_path: str) -> float:
    """Return media duration in seconds using ffprobe, then ffmpeg stderr."""
    ffprobe = os.path.join(os.path.dirname(_ffmpeg), "ffprobe") if os.path.isfile(_ffmpeg) else "ffprobe"
    if not os.path.isfile(ffprobe):
        ffprobe = "ffprobe"
    try:
        result = subprocess.run(
            [
                ffprobe, "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", media_path,
            ],
            capture_output=True, text=True,
        )
        if result.returncode == 0 and result.stdout.strip():
            return float(result.stdout.strip())
    except (OSError, ValueError):
        pass

    result = subprocess.run([_ffmpeg, "-i", media_path], capture_output=True, text=True)
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", result.stderr or "")
    if not match:
        raise RuntimeError(f"Could not determine duration of {media_path}")
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def plan_chunks(
    duration: float,
    chunk_s: float | None = None,
    overlap_s: float | None = None,
) -> list[tuple[float, float, float, float]]:
    """
    Return [(extract_start, extract_end, keep_start, keep_end), ...].

    Each extract window includes a small overlap so words on a boundary are
    not lost. Keep windows partition [0, duration] with no overlap.
    """
    chunk_s = float(chunk_s if chunk_s is not None else chunk_seconds())
    overlap_s = float(overlap_s if overlap_s is not None else overlap_seconds())
    duration = max(0.0, float(duration))
    if duration <= 0:
        return []
    if duration <= chunk_s:
        return [(0.0, duration, 0.0, duration)]

    chunks: list[tuple[float, float, float, float]] = []
    keep_start = 0.0
    while keep_start < duration - 1e-6:
        keep_end = min(duration, keep_start + chunk_s)
        extract_start = max(0.0, keep_start - (overlap_s if keep_start > 0 else 0.0))
        extract_end = min(duration, keep_end + (overlap_s if keep_end < duration else 0.0))
        chunks.append((extract_start, extract_end, keep_start, keep_end))
        keep_start = keep_end
    return chunks


def extract_audio_chunk(video_path: str, start: float, end: float, wav_path: str) -> str:
    """Decode [start, end] to a 16 kHz mono WAV on disk. Does not buffer PCM in Python."""
    duration = max(0.01, float(end) - float(start))
    cmd = [
        _ffmpeg, "-nostdin", "-y",
        "-ss", f"{start:.3f}",
        "-t", f"{duration:.3f}",
        "-i", video_path,
        "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
        "-c:a", "pcm_s16le",
        wav_path,
    ]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0 or not os.path.isfile(wav_path) or os.path.getsize(wav_path) == 0:
        err = (proc.stderr or b"").decode("utf-8", "replace")[-800:]
        raise RuntimeError(f"FFmpeg audio chunk decode failed for {video_path} [{start:.1f}-{end:.1f}s]:\n{err}")
    return wav_path


def _offset_segments(segments: list[dict], offset: float) -> list[dict]:
    shifted = []
    for seg in segments:
        words = []
        for word in seg.get("words") or []:
            words.append({
                "word": word.get("word", ""),
                "start": float(word.get("start", 0.0)) + offset,
                "end": float(word.get("end", 0.0)) + offset,
            })
        shifted.append({
            "start": float(seg.get("start", 0.0)) + offset,
            "end": float(seg.get("end", 0.0)) + offset,
            "text": (seg.get("text") or "").strip(),
            "words": words,
        })
    return shifted


def keep_segments_in_window(
    segments: list[dict],
    keep_start: float,
    keep_end: float,
    include_end: bool = False,
) -> list[dict]:
    """Keep words/segments whose midpoint falls inside [keep_start, keep_end)."""
    kept = []

    def _in_window(mid: float) -> bool:
        if keep_start <= mid < keep_end:
            return True
        return include_end and abs(mid - keep_end) < 1e-3

    for seg in segments:
        words = []
        for word in seg.get("words") or []:
            mid = (float(word.get("start", 0.0)) + float(word.get("end", 0.0))) / 2.0
            if _in_window(mid):
                words.append(word)
        if words:
            text = " ".join(w.get("word", "").strip() for w in words if w.get("word", "").strip())
            kept.append({
                "start": float(words[0]["start"]),
                "end": float(words[-1]["end"]),
                "text": text or (seg.get("text") or "").strip(),
                "words": words,
            })
            continue
        mid = (float(seg.get("start", 0.0)) + float(seg.get("end", 0.0))) / 2.0
        if _in_window(mid):
            kept.append(seg)
    return kept


def _checkpoint_path(video_path: str) -> str:
    return os.path.splitext(video_path)[0] + ".transcript.partial.json"


def _transcribe_whisperx_chunk(wav_path: str, model, align_bundle: dict) -> dict:
    import whisperx

    audio = whisperx.load_audio(wav_path)
    result = model.transcribe(audio, batch_size=4)
    language = result.get("language") or "en"
    if align_bundle.get("language") != language or align_bundle.get("model") is None:
        align_model, metadata = whisperx.load_align_model(language_code=language, device="cpu")
        align_bundle["language"] = language
        align_bundle["model"] = align_model
        align_bundle["metadata"] = metadata
    aligned = whisperx.align(
        result["segments"], align_bundle["model"], align_bundle["metadata"], audio, "cpu",
        return_char_alignments=False,
    )
    aligned["language"] = language
    return aligned


def _segments_from_faster_whisper(segments) -> list[dict]:
    out_segments = []
    for seg in segments:
        words = []
        for word in seg.words or []:
            token = (word.word or "").strip()
            if not token:
                continue
            words.append({
                "word": token,
                "start": float(word.start),
                "end": float(word.end),
            })
        out_segments.append({
            "start": float(seg.start),
            "end": float(seg.end),
            "text": (seg.text or "").strip(),
            "words": words,
        })
    return out_segments


def transcribe(video_path: str, model_size: str = "base") -> str:
    """
    Transcribe the audio from video_path.
    Returns the path to the saved JSON transcript.
    """
    if not os.path.exists(video_path):
        raise FileNotFoundError(f"Video not found: {video_path}")

    duration = probe_duration(video_path)
    chunks = plan_chunks(duration)
    backend = _backend()
    rss = _rss_mb()
    rss_note = f"  |  rss: {rss:.0f} MB" if rss is not None else ""
    print(
        f"Transcribing {duration:.1f}s in {len(chunks)} chunk(s) "
        f"of ~{chunk_seconds():.0f}s{rss_note}"
    )

    checkpoint_path = _checkpoint_path(video_path)
    checkpoint = load_json(checkpoint_path, {})
    merged: list[dict] = list(checkpoint.get("segments") or [])
    language = checkpoint.get("language") or "en"
    resume_from = float(checkpoint.get("completed_until") or 0.0)
    if merged and resume_from > 0:
        print(f"  Resuming transcription from {resume_from:.1f}s ({len(merged)} segments already saved)")

    model = None
    align_bundle: dict = {"language": None, "model": None, "metadata": None}
    if backend == "whisperx":
        import whisperx

        compute_type = os.environ.get("WHISPER_COMPUTE_TYPE", "float32")
        print(f"Using WhisperX  |  device: cpu  |  model: {model_size}  |  compute: {compute_type}")
        model = whisperx.load_model(model_size, device="cpu", compute_type=compute_type)
    else:
        from faster_whisper import WhisperModel

        compute_type = os.environ.get("WHISPER_COMPUTE_TYPE", "int8")
        print(f"Using faster-whisper  |  device: cpu  |  model: {model_size}  |  compute: {compute_type}")
        model = WhisperModel(model_size, device="cpu", compute_type=compute_type)

    tmp_dir = tempfile.mkdtemp(prefix="contentos_transcribe_")
    try:
        for index, (extract_start, extract_end, keep_start, keep_end) in enumerate(chunks, 1):
            if keep_end <= resume_from + 1e-3:
                continue
            wav_path = os.path.join(tmp_dir, f"chunk_{index:03d}.wav")
            print(
                f"  Chunk {index}/{len(chunks)}: extract {extract_start:.1f}–{extract_end:.1f}s, "
                f"keep {keep_start:.1f}–{keep_end:.1f}s"
            )
            extract_audio_chunk(video_path, extract_start, extract_end, wav_path)

            if backend == "whisperx":
                result = _transcribe_whisperx_chunk(wav_path, model, align_bundle)
                language = result.get("language") or language
                raw_segments = result.get("segments") or []
            else:
                segments, info = model.transcribe(wav_path, word_timestamps=True, vad_filter=True)
                language = getattr(info, "language", language) or language
                raw_segments = _segments_from_faster_whisper(segments)

            shifted = _offset_segments(raw_segments, extract_start)
            kept = keep_segments_in_window(
                shifted, keep_start, keep_end, include_end=(index == len(chunks)),
            )
            merged.extend(kept)

            try:
                os.unlink(wav_path)
            except OSError:
                pass
            gc.collect()

            atomic_write_json(checkpoint_path, {
                "language": language,
                "completed_until": keep_end,
                "chunk_seconds": chunk_seconds(),
                "segments": merged,
            })
            rss = _rss_mb()
            if rss is not None:
                print(f"    ✓ kept {len(kept)} segment(s)  |  rss {rss:.0f} MB")
            else:
                print(f"    ✓ kept {len(kept)} segment(s)")
    finally:
        for name in os.listdir(tmp_dir):
            try:
                os.unlink(os.path.join(tmp_dir, name))
            except OSError:
                pass
        try:
            os.rmdir(tmp_dir)
        except OSError:
            pass

    result = {"language": language, "segments": merged}
    transcript_path = os.path.splitext(video_path)[0] + ".transcript.json"
    atomic_write_json(transcript_path, result)
    if os.path.isfile(checkpoint_path):
        try:
            os.unlink(checkpoint_path)
        except OSError:
            pass

    word_count = sum(len(seg.get("words", [])) for seg in result["segments"])
    print(f"\n✓ Transcribed {word_count} words → {transcript_path}")
    return transcript_path


def load_transcript(transcript_path: str) -> dict:
    with open(transcript_path, "r", encoding="utf-8") as f:
        return json.load(f)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python transcriber.py <video.mp4> [model_size]")
        print("  model sizes: tiny, base, small, medium, large-v2  (default: base)")
        sys.exit(1)

    video = sys.argv[1]
    size = sys.argv[2] if len(sys.argv) > 2 else "base"
    path = transcribe(video, model_size=size)
    print(f"Transcript saved to: {path}")

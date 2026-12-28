"""
Step 2 — Transcribe a video file.
Prefers WhisperX when installed; otherwise uses faster-whisper on CPU.
Produces a JSON file with word-level timestamps next to the video file.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

from json_io import atomic_write_json
from paths import ffmpeg_bin

_ffmpeg = ffmpeg_bin()
_ffmpeg_dir = os.path.dirname(_ffmpeg) if os.path.isfile(_ffmpeg) else ""
if _ffmpeg_dir:
    os.environ["PATH"] = _ffmpeg_dir + os.pathsep + os.environ.get("PATH", "")


def _backend() -> str:
    forced = os.environ.get("TRANSCRIBER", "").strip().lower()
    if forced in ("whisperx", "faster-whisper", "faster_whisper"):
        return "whisperx" if forced == "whisperx" else "faster-whisper"
    try:
        import whisperx  # noqa: F401

        return "whisperx"
    except ImportError:
        return "faster-whisper"


def _transcribe_whisperx(video_path: str, model_size: str) -> dict:
    import whisperx

    device = "cpu"
    compute_type = os.environ.get("WHISPER_COMPUTE_TYPE", "float32")
    print(f"Using WhisperX  |  device: {device}  |  model: {model_size}  |  compute: {compute_type}")

    print("Loading Whisper model...")
    model = whisperx.load_model(model_size, device=device, compute_type=compute_type)

    print("Transcribing audio...")
    audio = whisperx.load_audio(video_path)
    result = model.transcribe(audio, batch_size=4)

    print("Aligning word timestamps...")
    align_model, metadata = whisperx.load_align_model(
        language_code=result["language"], device=device
    )
    result = whisperx.align(
        result["segments"], align_model, metadata, audio, device,
        return_char_alignments=False,
    )
    return result


def _av_open_kwargs() -> dict:
    """PyAV 19 dropped metadata_errors; older releases need it to ignore bad tags."""
    try:
        import av
    except ImportError:
        return {}
    try:
        major = int(str(getattr(av, "__version__", "0")).split(".")[0])
    except ValueError:
        major = 0
    if major and major < 19:
        return {"metadata_errors": "ignore"}
    return {}


def _decode_audio_ffmpeg(video_path: str, sampling_rate: int = 16000):
    """Decode mono 16 kHz float32 audio with FFmpeg, bypassing PyAV."""
    import numpy as np

    cmd = [
        _ffmpeg, "-nostdin", "-threads", "0",
        "-i", video_path,
        "-f", "s16le", "-ac", "1", "-acodec", "pcm_s16le",
        "-ar", str(sampling_rate),
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0 or not proc.stdout:
        err = (proc.stderr or b"").decode("utf-8", "replace")[-800:]
        raise RuntimeError(f"FFmpeg audio decode failed for {video_path}:\n{err}")
    return np.frombuffer(proc.stdout, np.int16).astype(np.float32) / 32768.0


def _load_audio_for_whisper(video_path: str):
    """
    Prefer faster-whisper's PyAV decoder. Fall back to FFmpeg when av.open()
    rejects metadata_errors (PyAV 19+) or decode otherwise fails.
    Returning a numpy array skips faster-whisper's own decode_audio() call.
    """
    try:
        import av
        from faster_whisper.audio import decode_audio

        open_kwargs = _av_open_kwargs()
        with av.open(video_path, mode="r", **open_kwargs):
            pass
        return decode_audio(video_path)
    except Exception as exc:
        print(f"  PyAV decode unavailable ({exc}); falling back to FFmpeg audio decode")
        return _decode_audio_ffmpeg(video_path)


def _transcribe_faster_whisper(video_path: str, model_size: str) -> dict:
    from faster_whisper import WhisperModel

    compute_type = os.environ.get("WHISPER_COMPUTE_TYPE", "int8")
    print(f"Using faster-whisper  |  device: cpu  |  model: {model_size}  |  compute: {compute_type}")
    model = WhisperModel(model_size, device="cpu", compute_type=compute_type)
    audio = _load_audio_for_whisper(video_path)
    segments, info = model.transcribe(audio, word_timestamps=True, vad_filter=True)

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

    return {
        "language": getattr(info, "language", "en"),
        "segments": out_segments,
    }


def transcribe(video_path: str, model_size: str = "base") -> str:
    """
    Transcribe the audio from video_path.
    Returns the path to the saved JSON transcript.
    """
    if not os.path.exists(video_path):
        raise FileNotFoundError(f"Video not found: {video_path}")

    backend = _backend()
    if backend == "whisperx":
        result = _transcribe_whisperx(video_path, model_size)
    else:
        result = _transcribe_faster_whisper(video_path, model_size)

    transcript_path = os.path.splitext(video_path)[0] + ".transcript.json"
    atomic_write_json(transcript_path, result)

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

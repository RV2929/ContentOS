import os
import subprocess
from unittest.mock import MagicMock, patch

import transcriber
from paths import ffmpeg_bin


def _make_mp4(path: str, duration: float = 3.0) -> None:
    result = subprocess.run(
        [
            ffmpeg_bin(), "-y",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
            "-f", "lavfi", "-i", f"color=c=black:s=320x240:d={duration}",
            "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            path,
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr[-800:]


def test_plan_chunks_keeps_short_audio_in_one_window():
    chunks = transcriber.plan_chunks(90, chunk_s=720, overlap_s=8)
    assert chunks == [(0.0, 90, 0.0, 90)]


def test_plan_chunks_splits_a_three_hour_episode():
    duration = 3 * 3600
    chunks = transcriber.plan_chunks(duration, chunk_s=720, overlap_s=8)
    assert len(chunks) == 15
    assert chunks[0] == (0.0, 728.0, 0.0, 720.0)
    assert chunks[1][0] == 712.0
    assert chunks[-1][3] == duration
    keep_windows = [(keep_start, keep_end) for _, _, keep_start, keep_end in chunks]
    assert keep_windows[0][0] == 0.0
    for prev, current in zip(keep_windows, keep_windows[1:]):
        assert prev[1] == current[0]


def test_keep_segments_in_window_drops_overlap_words():
    segments = [{
        "start": 710.0,
        "end": 730.0,
        "text": "boundary words",
        "words": [
            {"word": "before", "start": 710.0, "end": 712.0},
            {"word": "keep", "start": 721.0, "end": 723.0},
            {"word": "after", "start": 729.0, "end": 731.0},
        ],
    }]
    kept = transcriber.keep_segments_in_window(segments, 720.0, 1440.0)
    assert [w["word"] for w in kept[0]["words"]] == ["keep", "after"]


def test_extract_audio_chunk_writes_wav(tmp_path):
    video = tmp_path / "episode.mp4"
    wav = tmp_path / "chunk.wav"
    _make_mp4(str(video), duration=2.0)
    transcriber.extract_audio_chunk(str(video), 0.0, 1.5, str(wav))
    assert wav.exists() and wav.stat().st_size > 1000
    duration = transcriber.probe_duration(str(wav))
    assert 1.2 <= duration <= 1.8


def test_transcribe_long_file_uses_chunks_and_writes_json(tmp_path, monkeypatch):
    video = tmp_path / "long.mp4"
    _make_mp4(str(video), duration=3.0)
    monkeypatch.setenv("TRANSCRIBER", "faster-whisper")
    monkeypatch.setenv("TRANSCRIBE_CHUNK_SECONDS", "1")
    monkeypatch.setenv("TRANSCRIBE_CHUNK_OVERLAP", "0.2")

    class FakeWord:
        def __init__(self, word, start, end):
            self.word = word
            self.start = start
            self.end = end

    class FakeSeg:
        def __init__(self, start, end, text, words):
            self.start = start
            self.end = end
            self.text = text
            self.words = words

    class FakeInfo:
        language = "en"

    fake_model = MagicMock()

    def fake_transcribe(path, word_timestamps=True, vad_filter=True):
        segs = [FakeSeg(0.0, 0.4, "Hello", [FakeWord("Hello", 0.0, 0.4)])]
        return segs, FakeInfo()

    fake_model.transcribe.side_effect = fake_transcribe

    with patch("faster_whisper.WhisperModel", return_value=fake_model):
        out = transcriber.transcribe(str(video), model_size="tiny")

    assert out.endswith(".transcript.json")
    data = transcriber.load_transcript(out)
    assert data["language"] == "en"
    assert data["segments"]
    assert fake_model.transcribe.call_count >= 2
    assert not os.path.exists(str(video).replace(".mp4", ".transcript.partial.json"))

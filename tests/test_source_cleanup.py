import os
from unittest.mock import patch

import contentos


def test_cleanup_source_download_deletes_mp4(tmp_path, monkeypatch):
    video = tmp_path / "episode.mp4"
    video.write_bytes(b"source-bytes")
    monkeypatch.setenv("DELETE_SOURCE_AFTER_CLIP", "1")

    contentos.cleanup_source_download(str(video))

    assert not video.exists()


def test_cleanup_source_download_respects_keep_flag(tmp_path, monkeypatch):
    video = tmp_path / "episode.mp4"
    video.write_bytes(b"source-bytes")
    monkeypatch.setenv("DELETE_SOURCE_AFTER_CLIP", "0")

    contentos.cleanup_source_download(str(video))

    assert video.exists()


def test_run_deletes_source_when_transcribe_fails(tmp_path, monkeypatch):
    video = tmp_path / "podcast.mp4"
    video.write_bytes(b"source-bytes")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("DELETE_SOURCE_AFTER_CLIP", "1")
    monkeypatch.setenv("SYNC_TO_GITHUB", "0")

    with patch("downloader.download_video", return_value=(str(video), {"title": "Podcast"})), \
            patch("transcriber.transcribe", side_effect=RuntimeError("decode failed")):
        try:
            contentos.run("https://youtu.be/example")
            raise AssertionError("expected transcription failure")
        except RuntimeError as exc:
            assert "decode failed" in str(exc)

    assert not video.exists()


def test_run_deletes_source_when_analysis_returns_no_clips(tmp_path, monkeypatch):
    video = tmp_path / "podcast.mp4"
    video.write_bytes(b"source-bytes")
    transcript = tmp_path / "podcast.transcript.json"
    transcript.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("DELETE_SOURCE_AFTER_CLIP", "1")
    monkeypatch.setenv("SYNC_TO_GITHUB", "0")

    with patch("downloader.download_video", return_value=(str(video), {"title": "Podcast"})), \
            patch("transcriber.transcribe", return_value=str(transcript)), \
            patch("analyzer.find_viral_clips", return_value=[]):
        assert contentos.run("https://youtu.be/example") == []

    assert not video.exists()

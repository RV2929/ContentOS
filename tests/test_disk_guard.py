import os

import pytest

import disk_guard


def test_required_bytes_covers_merge_peak_and_render_headroom(monkeypatch):
    monkeypatch.delenv("DISK_MIN_FREE_BYTES", raising=False)
    monkeypatch.delenv("DISK_RENDER_HEADROOM_BYTES", raising=False)
    estimated = 700 * 1024 * 1024
    needed = disk_guard.required_bytes_for_download(estimated)
    assert needed >= int(estimated * disk_guard.DOWNLOAD_PEAK_FACTOR)
    assert needed >= disk_guard.min_free_bytes()


def test_ensure_free_space_raises_storage_pause(tmp_path, monkeypatch):
    monkeypatch.setattr(disk_guard, "free_bytes", lambda path=None: 10)
    with pytest.raises(disk_guard.StoragePause, match="CONTENTOS_STORAGE_PAUSE"):
        disk_guard.ensure_free_space(tmp_path, 100, "download")


def test_no_space_error_detection():
    err = OSError(28, "No space left on device")
    assert disk_guard.is_no_space_error(err)
    assert disk_guard.is_no_space_error(disk_guard.StoragePause("CONTENTOS_STORAGE_PAUSE"))
    assert not disk_guard.is_no_space_error(RuntimeError("network"))

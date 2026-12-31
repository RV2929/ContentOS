'use strict';

const { describe, it } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const {
  diskUsage,
  shouldPauseForStorage,
  isNoSpaceError,
  isStoragePauseError,
  healthDiskPayload,
  STORAGE_PAUSE_EXIT_CODE,
} = require('../dashboard/lib/diskGuard');

describe('diskGuard', () => {
  it('reports usage for a real directory', () => {
    const usage = diskUsage(os.tmpdir());
    assert.equal(usage.ok, true);
    assert.ok(usage.totalBytes > 0);
    assert.ok(usage.freeBytes >= 0);
    assert.ok(usage.usedPercent >= 0);
  });

  it('pauses below the free-space floor and resumes only after the higher watermark', () => {
    const minFree = 1000;
    const resumeFree = 1500;
    assert.equal(shouldPauseForStorage({ ok: true, freeBytes: 999 }, { paused: false, minFree, resumeFree }), true);
    assert.equal(shouldPauseForStorage({ ok: true, freeBytes: 1200 }, { paused: false, minFree, resumeFree }), false);
    assert.equal(shouldPauseForStorage({ ok: true, freeBytes: 1200 }, { paused: true, minFree, resumeFree }), true);
    assert.equal(shouldPauseForStorage({ ok: true, freeBytes: 1500 }, { paused: true, minFree, resumeFree }), false);
  });

  it('detects ENOSPC and storage-pause failures', () => {
    assert.equal(isNoSpaceError({ code: 'ENOSPC', message: 'no space left on device, write' }), true);
    assert.equal(isStoragePauseError({ exitCode: STORAGE_PAUSE_EXIT_CODE, message: 'exited 75' }), true);
    assert.equal(isStoragePauseError({ message: 'CONTENTOS_STORAGE_PAUSE: need more space' }), true);
    assert.equal(isNoSpaceError({ message: 'network timeout' }), false);
  });

  it('builds a health payload without flipping ok', () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'contentos-disk-'));
    const usage = diskUsage(dir);
    const payload = healthDiskPayload(usage, { pausedForStorage: true, pauseReason: 'low disk space' });
    assert.equal(payload.pausedForStorage, true);
    assert.equal(payload.pauseReason, `only ${usage.freeBytes} bytes free`);
    assert.equal(payload.disk.path, dir);
  });

  it('clears a stale pauseReason after storage recovers', () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'contentos-disk-'));
    const payload = healthDiskPayload(diskUsage(dir), {
      pausedForStorage: false,
      pauseReason: 'only 12 bytes free',
    });
    assert.equal(payload.pausedForStorage, false);
    assert.equal(payload.pauseReason, null);
  });
});

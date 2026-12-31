'use strict';

const fs = require('fs');

const DEFAULT_MIN_FREE_BYTES = 1536 * 1024 * 1024; // 1.5 GiB
const DEFAULT_RESUME_FREE_BYTES = 1792 * 1024 * 1024; // 1.75 GiB
const STORAGE_PAUSE_EXIT_CODE = 75;

function envBytes(name, fallback) {
  const raw = process.env[name];
  if (raw == null || String(raw).trim() === '') return fallback;
  const value = Number(raw);
  return Number.isFinite(value) && value >= 0 ? value : fallback;
}

function minFreeBytes() {
  return envBytes('DISK_MIN_FREE_BYTES', DEFAULT_MIN_FREE_BYTES);
}

function resumeFreeBytes() {
  return Math.max(minFreeBytes(), envBytes('DISK_RESUME_FREE_BYTES', DEFAULT_RESUME_FREE_BYTES));
}

function isNoSpaceError(err) {
  if (!err) return false;
  if (err.code === 'ENOSPC' || err.errno === -28 || err.errno === 28) return true;
  const text = [err.code, err.errno, err.message, String(err)].filter(Boolean).join(' ');
  return /ENOSPC|no space left on device|Errno 28/i.test(text);
}

function isStoragePauseError(err) {
  if (!err) return false;
  if (err.exitCode === STORAGE_PAUSE_EXIT_CODE || err.code === STORAGE_PAUSE_EXIT_CODE) return true;
  if (isNoSpaceError(err)) return true;
  return /CONTENTOS_STORAGE_PAUSE|paused for storage/i.test(String(err.message || err));
}

function diskUsage(targetPath) {
  const resolved = targetPath || '.';
  try {
    const stats = fs.statfsSync(resolved);
    const totalBytes = Number(stats.blocks) * Number(stats.bsize);
    const freeBytes = Number(stats.bavail) * Number(stats.bsize);
    const usedBytes = Math.max(0, totalBytes - freeBytes);
    const usedPercent = totalBytes > 0 ? Math.round((usedBytes / totalBytes) * 1000) / 10 : 0;
    return {
      path: resolved,
      totalBytes,
      usedBytes,
      freeBytes,
      usedPercent,
      ok: true,
    };
  } catch (err) {
    return {
      path: resolved,
      totalBytes: 0,
      usedBytes: 0,
      freeBytes: 0,
      usedPercent: 0,
      ok: false,
      error: err.message,
    };
  }
}

function shouldPauseForStorage(usage, { paused = false, minFree = minFreeBytes(), resumeFree = resumeFreeBytes() } = {}) {
  if (!usage || usage.ok === false) return paused;
  if (paused) return usage.freeBytes < resumeFree;
  return usage.freeBytes < minFree;
}

function currentPauseReason(usage, { pausedForStorage = false, pauseReason = null } = {}) {
  if (!pausedForStorage) return null;
  if (usage && usage.ok && Number.isFinite(usage.freeBytes)) {
    return `only ${usage.freeBytes} bytes free`;
  }
  return pauseReason || 'low disk space';
}

function healthDiskPayload(usage, { pausedForStorage = false, pauseReason = null } = {}) {
  return {
    disk: {
      path: usage.path,
      totalBytes: usage.totalBytes,
      usedBytes: usage.usedBytes,
      freeBytes: usage.freeBytes,
      usedPercent: usage.usedPercent,
      minFreeBytes: minFreeBytes(),
      resumeFreeBytes: resumeFreeBytes(),
    },
    pausedForStorage: !!pausedForStorage,
    pauseReason: currentPauseReason(usage, { pausedForStorage, pauseReason }),
  };
}

module.exports = {
  DEFAULT_MIN_FREE_BYTES,
  DEFAULT_RESUME_FREE_BYTES,
  STORAGE_PAUSE_EXIT_CODE,
  minFreeBytes,
  resumeFreeBytes,
  isNoSpaceError,
  isStoragePauseError,
  diskUsage,
  shouldPauseForStorage,
  currentPauseReason,
  healthDiskPayload,
};

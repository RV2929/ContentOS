'use strict';

const fs = require('fs');
const path = require('path');
const { shouldDeleteClip } = require('./schedulerLogic');

const DOWNLOAD_ARTIFACT_RE = /\.(mp4|m4a|webm|mkv|mov|part|ytdl|temp|wav)$/i;
const DOWNLOAD_SIDECAR_RE = /\.(transcript\.json|transcript\.partial\.json|clips\.json)$/i;
const PROTECTED_NAME_RE = /(^|[._-])(cookie|cookies|token|tokens|credential|credentials|schedule|queue|state|config)([._-]|$)/i;

function isProtectedDataFile(filename) {
  const base = path.basename(filename || '');
  if (!base) return true;
  if (PROTECTED_NAME_RE.test(base)) return true;
  if (/^yt-tokens-/i.test(base)) return true;
  if (/^yt-credentials/i.test(base)) return true;
  return false;
}

function isDownloadArtifact(filename) {
  const base = path.basename(filename || '');
  if (!base || isProtectedDataFile(base)) return false;
  if (base.endsWith('.tmp') || base.startsWith('.')) return DOWNLOAD_ARTIFACT_RE.test(base) || DOWNLOAD_SIDECAR_RE.test(base);
  return DOWNLOAD_ARTIFACT_RE.test(base) || DOWNLOAD_SIDECAR_RE.test(base) || /\.f\d+\./i.test(base);
}

function safeUnlink(filePath) {
  try {
    fs.unlinkSync(filePath);
    return true;
  } catch (err) {
    if (err && err.code === 'ENOENT') return false;
    throw err;
  }
}

function sweepDownloads(downloadsDir, { keepPaths = [] } = {}) {
  const keep = new Set((keepPaths || []).map((p) => path.resolve(p)));
  const deleted = [];
  let entries = [];
  try {
    entries = fs.readdirSync(downloadsDir);
  } catch (err) {
    if (err && err.code === 'ENOENT') return deleted;
    throw err;
  }

  for (const name of entries) {
    const filePath = path.join(downloadsDir, name);
    let stat;
    try {
      stat = fs.statSync(filePath);
    } catch (_) {
      continue;
    }
    if (!stat.isFile()) continue;
    if (keep.has(path.resolve(filePath))) continue;
    if (!isDownloadArtifact(name)) continue;
    if (safeUnlink(filePath)) deleted.push(name);
  }
  return deleted;
}

function sweepStaleJsonTemps(dataDir) {
  const deleted = [];
  let entries = [];
  try {
    entries = fs.readdirSync(dataDir);
  } catch (err) {
    if (err && err.code === 'ENOENT') return deleted;
    throw err;
  }
  for (const name of entries) {
    if (!/^\..+\.tmp$/.test(name)) continue;
    const filePath = path.join(dataDir, name);
    try {
      if (!fs.statSync(filePath).isFile()) continue;
      if (safeUnlink(filePath)) deleted.push(name);
    } catch (_) { /* ignore races */ }
  }
  return deleted;
}

function clipStillNeeded(entry, { instagramEnabled = false } = {}) {
  if (!entry || typeof entry !== 'object') return true;
  if (entry.fileDeleted) return false;
  if (entry.status === 'pending' || entry.status === 'uploading') return true;
  if (entry.status === 'failed' || entry.status === 'sample') return true;
  if (instagramEnabled && entry.bufferStatus && entry.bufferStatus !== 'done') return true;
  return entry.status !== 'done';
}

function postedClipsReadyToDelete(schedule, options = {}) {
  const ready = [];
  for (const [filename, entry] of Object.entries(schedule || {})) {
    if (shouldDeleteClip(entry, options)) ready.push(filename);
  }
  return ready;
}

function isUnscheduledClip(filename, schedule, state) {
  if (schedule && schedule[filename]) return false;
  if (state && state[filename]) return false;
  return true;
}

module.exports = {
  isProtectedDataFile,
  isDownloadArtifact,
  sweepDownloads,
  sweepStaleJsonTemps,
  clipStillNeeded,
  postedClipsReadyToDelete,
  isUnscheduledClip,
};

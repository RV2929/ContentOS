'use strict';

const {
  DEFAULT_CHANNEL_UPLOAD_CAP,
  configuredChannelCap,
  classifyYoutubeUploadError,
  isQuotaOrLimitFailure,
} = require('./youtubeUploadPolicy');

const MAX_UPLOAD_RETRIES = 5;
const BASE_BACKOFF_MS = 30 * 1000;
const MAX_BACKOFF_MS = 30 * 60 * 1000;
const LEGACY_FALLBACK_ACCOUNT_ID = 'yt-1';
const DEFAULT_DAILY_CAP_YT = DEFAULT_CHANNEL_UPLOAD_CAP;
const DEFAULT_DAILY_CAP_IG = 20;

function positiveIntFromEnv(names, fallback) {
  for (const name of names) {
    const raw = process.env[name];
    if (raw == null || String(raw).trim() === '') continue;
    const value = parseInt(raw, 10);
    if (Number.isFinite(value) && value > 0) return value;
  }
  return fallback;
}

function dailyYoutubeCap(channel) {
  return configuredChannelCap(channel || 'podcast');
}

function dailyInstagramCap() {
  return positiveIntFromEnv(['IG_DAILY_CAP', 'DAILY_CAP_IG'], DEFAULT_DAILY_CAP_IG);
}

const CHANNEL_ACCOUNT_MAP = {
  podcast: 'yo-1782235160731',
  minddecoded: 'yo-1783518807860',
  football: 'yo-1783518807860',
  founders: 'yo-1783880594361',
  streamers: 'yo-1783880594361',
};

const DEFAULT_YOUTUBE_ACCOUNTS = [
  { id: 'yo-1782235160731', platform: 'youtube', name: 'Clipperz29' },
  { id: 'yo-1783518807860', platform: 'youtube', name: 'MindDecoded29' },
  { id: 'yo-1783880594361', platform: 'youtube', name: 'Founders29x' },
];

const CHANNEL_CLIP_FOLDERS = ['podcast', 'minddecoded', 'founders', 'football', 'streamers', 'tiktok'];
const TIKTOK_CHANNEL_ALIASES = new Set(['tiktok', 'yteditsss', 'yteditsss_', 'speed']);

function isTiktokChannel(channel) {
  if (!channel) return false;
  return TIKTOK_CHANNEL_ALIASES.has(String(channel).trim().toLowerCase());
}

function normalizeChannel(channel) {
  if (channel === 'minddecoded' || channel === 'football') return 'minddecoded';
  if (channel === 'founders' || channel === 'streamers') return 'founders';
  if (isTiktokChannel(channel)) return 'tiktok';
  return 'podcast';
}

function accountIdForChannel(channel) {
  if (isTiktokChannel(channel) || normalizeChannel(channel) === 'tiktok') return null;
  return CHANNEL_ACCOUNT_MAP[normalizeChannel(channel)] || CHANNEL_ACCOUNT_MAP.podcast;
}

function resolveAccountIdForChannel(channel, connectedAccountIds) {
  if (isTiktokChannel(channel) || normalizeChannel(channel) === 'tiktok') return null;
  const preferred = accountIdForChannel(channel);
  if (!connectedAccountIds) return preferred;
  const connected = connectedAccountIds instanceof Set
    ? connectedAccountIds
    : new Set(connectedAccountIds);
  if (connected.has(preferred)) return preferred;
  if (connected.has(LEGACY_FALLBACK_ACCOUNT_ID)) return LEGACY_FALLBACK_ACCOUNT_ID;
  return preferred;
}

function errorText(err) {
  if (!err) return '';
  if (typeof err === 'string') return err;
  const nested = err.errors && err.errors[0] && err.errors[0].message;
  return [err.code, err.errno, nested, err.message, String(err)].filter(Boolean).join(' ');
}

function classifyUploadError(err) {
  const kind = classifyYoutubeUploadError(err);
  // Keep the historical "quota" label for channel upload limits so older
  // callers still treat that case as a deferral rather than a fatal error.
  if (kind === 'channel_limit') return 'quota';
  return kind;
}

function nextBackoffMs(retryCount) {
  const n = Math.max(0, Number(retryCount) || 0);
  return Math.min(MAX_BACKOFF_MS, BASE_BACKOFF_MS * 2 ** n);
}

function recoverStuckSchedule(schedule) {
  let changed = false;
  if (!schedule || typeof schedule !== 'object' || Array.isArray(schedule)) {
    return { schedule: schedule || {}, changed: false };
  }
  for (const entry of Object.values(schedule)) {
    if (!entry || typeof entry !== 'object') continue;
    if (entry.status === 'uploading') {
      entry.status = 'pending';
      entry.recoveredFromStuck = true;
      delete entry.uploadStartedAt;
      changed = true;
    }
    if (entry.bufferStatus === 'uploading') {
      entry.bufferStatus = 'pending';
      delete entry.bufferStartedAt;
      changed = true;
    }
  }
  return { schedule, changed };
}

function tomorrowStartIso(now = new Date()) {
  const next = new Date(now.getTime());
  next.setUTCDate(next.getUTCDate() + 1);
  next.setUTCHours(0, 5, 0, 0);
  return next.toISOString();
}

function deferChannelUntilTomorrow(schedule, channel, now = new Date()) {
  const target = normalizeChannel(channel);
  const when = tomorrowStartIso(now);
  let deferred = 0;
  for (const entry of Object.values(schedule || {})) {
    if (!entry || typeof entry !== 'object') continue;
    if (normalizeChannel(entry.channel) !== target) continue;
    if (entry.status === 'pending' || entry.status === 'uploading') {
      entry.status = 'pending';
      entry.scheduledAt = when;
      entry.quotaDeferred = true;
      deferred += 1;
    }
  }
  return deferred;
}

function applyTransientRetry(entry, message, now = new Date()) {
  if (isQuotaOrLimitFailure({ error: message, errorKind: entry && entry.errorKind, errorReason: entry && entry.errorReason })) {
    entry.status = 'pending';
    entry.error = String(message || '').slice(0, 500);
    return 'retry';
  }
  const retryCount = entry.retryCount || 0;
  if (retryCount >= MAX_UPLOAD_RETRIES) {
    entry.status = 'failed';
    entry.error = `gave up after ${MAX_UPLOAD_RETRIES} retries: ${message}`.slice(0, 300);
    delete entry.retryAt;
    return 'failed';
  }
  entry.status = 'pending';
  entry.retryCount = retryCount + 1;
  entry.retryAt = new Date(now.getTime() + nextBackoffMs(retryCount)).toISOString();
  entry.error = String(message || '').slice(0, 200);
  return 'retry';
}

function isClipFullyPosted(entry, { instagramEnabled = true } = {}) {
  if (!entry || entry.status !== 'done') return false;
  const channel = normalizeChannel(entry.channel);
  if (channel === 'tiktok') return true;
  if (channel === 'podcast' && instagramEnabled) {
    return entry.bufferStatus === 'done';
  }
  return true;
}

function shouldDeleteClip(entry, { deleteAfterUpload = true, holdMs = 0, now = new Date(), instagramEnabled = true } = {}) {
  if (!deleteAfterUpload) return false;
  if (!isClipFullyPosted(entry, { instagramEnabled })) return false;
  if (entry.fileDeleted) return false;
  if (!holdMs) return true;
  const stamps = [entry.ytDoneAt, entry.bufferDoneAt, entry.scheduledAt]
    .map((v) => (v ? Date.parse(v) : NaN))
    .filter((n) => !Number.isNaN(n));
  const latest = stamps.length ? Math.max(...stamps) : 0;
  return now.getTime() >= latest + holdMs;
}

function instagramReady(entry, now = new Date()) {
  if (!entry) return false;
  if (entry.scheduledAt && new Date(entry.scheduledAt) > now) return false;
  if (entry.bufferRetryAt && new Date(entry.bufferRetryAt) > now) return false;
  if (entry.bufferStatus === 'done' || entry.bufferStatus === 'uploading') return false;
  if (entry.bufferRetry === true) return true;
  // Independent of YouTube: pending / uploading / done / failed YT states can all post.
  const igStatus = entry.bufferStatus;
  return !igStatus || igStatus === 'pending';
}

function resolveRetryAccountId(entry) {
  if (!entry) return accountIdForChannel('podcast');
  if (isTiktokChannel(entry.channel)) return null;
  return entry.accountId || accountIdForChannel(entry.channel);
}

module.exports = {
  MAX_UPLOAD_RETRIES,
  DEFAULT_DAILY_CAP_YT,
  DEFAULT_DAILY_CAP_IG,
  CHANNEL_ACCOUNT_MAP,
  CHANNEL_CLIP_FOLDERS,
  DEFAULT_YOUTUBE_ACCOUNTS,
  LEGACY_FALLBACK_ACCOUNT_ID,
  dailyYoutubeCap,
  dailyInstagramCap,
  isTiktokChannel,
  normalizeChannel,
  accountIdForChannel,
  resolveAccountIdForChannel,
  classifyUploadError,
  isQuotaOrLimitFailure,
  nextBackoffMs,
  recoverStuckSchedule,
  deferChannelUntilTomorrow,
  applyTransientRetry,
  isClipFullyPosted,
  shouldDeleteClip,
  instagramReady,
  resolveRetryAccountId,
  tomorrowStartIso,
};

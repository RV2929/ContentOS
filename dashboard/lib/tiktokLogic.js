'use strict';

const TIKTOK_CHANNEL = 'tiktok';
const TIKTOK_ALIASES = new Set(['tiktok', 'yteditsss', 'yteditsss_', 'speed']);
const TIKTOK_HANDLE = 'yteditsss_';
const MAX_FINISHED_CLIPS = 10;
const PEAK_BUDGET_BYTES = 230 * 1024 * 1024;
const HARD_FREE_FLOOR_BYTES = 256 * 1024 * 1024;
const WORKING_BYTES = 80 * 1024 * 1024;

function envFlag(name, fallback = false) {
  const raw = process.env[name];
  if (raw == null || String(raw).trim() === '') return fallback;
  return ['1', 'true', 'yes', 'on'].includes(String(raw).trim().toLowerCase());
}

function tiktokChannelEnabled() {
  return envFlag('TIKTOK_CHANNEL_ENABLED', false);
}

function tiktokPublishEnabled() {
  return envFlag('TIKTOK_PUBLISH_ENABLED', false);
}

function isTiktokChannel(channel) {
  if (!channel) return false;
  return TIKTOK_ALIASES.has(String(channel).trim().toLowerCase());
}

function londonParts(date = new Date()) {
  const fmt = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Europe/London',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  });
  const parts = Object.fromEntries(fmt.formatToParts(date).map((p) => [p.type, p.value]));
  return {
    year: Number(parts.year),
    month: Number(parts.month),
    day: Number(parts.day),
    hour: Number(parts.hour),
    minute: Number(parts.minute),
    second: Number(parts.second),
    dateKey: `${parts.year}-${parts.month}-${parts.day}`,
  };
}

function warmupDayNumber(startedAt, now = new Date()) {
  const start = londonParts(new Date(startedAt));
  const today = londonParts(now);
  const startUtc = Date.UTC(start.year, start.month - 1, start.day);
  const todayUtc = Date.UTC(today.year, today.month - 1, today.day);
  return Math.max(1, Math.round((todayUtc - startUtc) / 86400000) + 1);
}

function dailyCapForWarmupDay(dayNumber) {
  const day = Math.max(1, Number(dayNumber) || 1);
  if (day <= 3) return 3;
  if (day <= 7) return 4;
  if (day <= 10) return 6;
  if (day <= 14) return 8;
  return 10;
}

function minSpacingMs(dailyCap) {
  const cap = Math.max(1, Number(dailyCap) || 1);
  return Math.floor((16 * 3600 * 1000) / cap);
}

function canPublishTiktokNow(schedule, { startedAt, now = new Date() } = {}) {
  if (!startedAt) return { ok: false, reason: 'warmup has not started' };
  const today = londonParts(now).dateKey;
  const cap = dailyCapForWarmupDay(warmupDayNumber(startedAt, now));
  let postedToday = 0;
  let lastDone = 0;
  for (const entry of Object.values(schedule || {})) {
    if (!isTiktokChannel(entry.channel)) continue;
    if (entry.status === 'uploading') return { ok: false, reason: 'a TikTok publish is already in flight' };
    if (entry.status === 'done' && entry.tiktokDoneAt) {
      const doneAt = new Date(entry.tiktokDoneAt);
      if (londonParts(doneAt).dateKey === today) postedToday += 1;
      lastDone = Math.max(lastDone, doneAt.getTime());
    }
  }
  if (postedToday >= cap) return { ok: false, reason: `warmup cap reached (${postedToday}/${cap})` };
  if (lastDone && now.getTime() - lastDone < minSpacingMs(cap)) {
    return { ok: false, reason: 'waiting for the next London slot' };
  }
  return { ok: true, reason: 'ok', cap, postedToday };
}

function canStartTiktokWork({
  freeBytes,
  tiktokBytes,
  finishedUnposted,
  workingBytes = WORKING_BYTES,
  peakBudget = PEAK_BUDGET_BYTES,
  hardFloor = HARD_FREE_FLOOR_BYTES,
  maxFinished = MAX_FINISHED_CLIPS,
} = {}) {
  if (finishedUnposted >= maxFinished) {
    return { ok: false, reason: `already holding ${finishedUnposted} unposted TikTok clips` };
  }
  if (tiktokBytes + workingBytes > peakBudget) {
    return { ok: false, reason: 'TikTok peak disk budget would be exceeded' };
  }
  if (freeBytes < hardFloor + workingBytes) {
    return { ok: false, reason: 'free disk is below the TikTok safety floor' };
  }
  return { ok: true, reason: 'ok' };
}

function youtubeUploadAllowed(entry) {
  return !isTiktokChannel(entry && entry.channel);
}

function instagramUploadAllowed(entry) {
  return !isTiktokChannel(entry && entry.channel);
}

module.exports = {
  TIKTOK_CHANNEL,
  TIKTOK_HANDLE,
  MAX_FINISHED_CLIPS,
  PEAK_BUDGET_BYTES,
  HARD_FREE_FLOOR_BYTES,
  tiktokChannelEnabled,
  tiktokPublishEnabled,
  isTiktokChannel,
  warmupDayNumber,
  dailyCapForWarmupDay,
  minSpacingMs,
  canPublishTiktokNow,
  canStartTiktokWork,
  youtubeUploadAllowed,
  instagramUploadAllowed,
};

'use strict';

const PACIFIC_TZ = 'America/Los_Angeles';
const CHANNELS = ['podcast', 'minddecoded', 'founders'];
const DEFAULT_CHANNEL_UPLOAD_CAP = 10;
const DEFAULT_PROJECT_UPLOAD_CAP = 100;
const PROJECT_RESUME_AFTER_MIDNIGHT_MS = 5 * 60 * 1000;
const POST_RESET_GRACE_MS = 20 * 60 * 1000;
const POST_RESET_RETRY_MS = 15 * 60 * 1000;
const CHANNEL_PROBE_INITIAL_MS = 45 * 60 * 1000;
const CHANNEL_PROBE_MAX_MS = 4 * 60 * 60 * 1000;
const CAP_PROBE_INTERVAL_MS = 7 * 24 * 60 * 60 * 1000;
const ROLLING_WINDOW_MS = 24 * 60 * 60 * 1000;
const YOUTUBE_SCHEDULE_VERSION = 2;
const UPLOAD_STATE_FILENAME = 'youtube-upload-state.json';

function isTiktokChannel(channel) {
  if (!channel) return false;
  return ['tiktok', 'yteditsss', 'yteditsss_', 'speed'].includes(String(channel).trim().toLowerCase());
}

function normalizeChannel(channel) {
  if (channel === 'minddecoded' || channel === 'football') return 'minddecoded';
  if (channel === 'founders' || channel === 'streamers') return 'founders';
  if (isTiktokChannel(channel)) return 'tiktok';
  return 'podcast';
}

function positiveIntFromEnv(names, fallback) {
  for (const name of names) {
    const raw = process.env[name];
    if (raw == null || String(raw).trim() === '') continue;
    const value = parseInt(raw, 10);
    if (Number.isFinite(value) && value > 0) return value;
  }
  return fallback;
}

function envIsSet(names) {
  return names.some((name) => {
    const raw = process.env[name];
    return raw != null && String(raw).trim() !== '';
  });
}

function channelCapEnvNames(channel) {
  const key = normalizeChannel(channel).toUpperCase();
  return [`YT_DAILY_CAP_${key}`];
}

function globalCapEnvNames() {
  return ['YT_DAILY_CAP', 'DAILY_UPLOAD_CAP', 'DAILY_CAP_YT'];
}

function configuredChannelCap(channel) {
  const perChannel = positiveIntFromEnv(channelCapEnvNames(channel), 0);
  if (perChannel) return perChannel;
  return positiveIntFromEnv(globalCapEnvNames(), DEFAULT_CHANNEL_UPLOAD_CAP);
}

function channelCapIsExplicit(channel) {
  return envIsSet(channelCapEnvNames(channel)) || envIsSet(globalCapEnvNames());
}

function projectUploadCap() {
  return positiveIntFromEnv(['YT_PROJECT_DAILY_CAP', 'YT_PROJECT_UPLOAD_CAP'], DEFAULT_PROJECT_UPLOAD_CAP);
}

function tzOffsetMs(date, timeZone) {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat('en-US', {
      timeZone,
      hourCycle: 'h23',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    }).formatToParts(date).filter((part) => part.type !== 'literal').map((part) => [part.type, part.value]),
  );
  const asUtc = Date.UTC(
    Number(parts.year),
    Number(parts.month) - 1,
    Number(parts.day),
    Number(parts.hour),
    Number(parts.minute),
    Number(parts.second),
  );
  return asUtc - date.getTime();
}

function zonedLocalToUtcMs(year, month, day, hour, minute, second, timeZone) {
  let utc = Date.UTC(year, month - 1, day, hour, minute, second);
  for (let i = 0; i < 4; i += 1) {
    const offset = tzOffsetMs(new Date(utc), timeZone);
    utc = Date.UTC(year, month - 1, day, hour, minute, second) - offset;
  }
  return utc;
}

function pacificParts(now = new Date()) {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat('en-US', {
      timeZone: PACIFIC_TZ,
      hourCycle: 'h23',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    }).formatToParts(now).filter((part) => part.type !== 'literal').map((part) => [part.type, part.value]),
  );
  return {
    year: Number(parts.year),
    month: Number(parts.month),
    day: Number(parts.day),
    hour: Number(parts.hour),
    minute: Number(parts.minute),
    second: Number(parts.second),
  };
}

function pacificDayKey(now = new Date()) {
  const parts = pacificParts(now);
  return `${parts.year}-${String(parts.month).padStart(2, '0')}-${String(parts.day).padStart(2, '0')}`;
}

function addPacificCalendarDays(parts, dayOffset) {
  const shifted = new Date(Date.UTC(parts.year, parts.month - 1, parts.day + dayOffset));
  return {
    year: shifted.getUTCFullYear(),
    month: shifted.getUTCMonth() + 1,
    day: shifted.getUTCDate(),
  };
}

function pacificMidnightUtc(now = new Date(), dayOffset = 0) {
  const target = addPacificCalendarDays(pacificParts(now), dayOffset);
  return new Date(zonedLocalToUtcMs(target.year, target.month, target.day, 0, 0, 0, PACIFIC_TZ));
}

function nextPacificMidnight(now = new Date()) {
  const today = pacificMidnightUtc(now, 0);
  if (now.getTime() < today.getTime()) return today;
  return pacificMidnightUtc(now, 1);
}

function previousPacificMidnight(now = new Date()) {
  const today = pacificMidnightUtc(now, 0);
  if (now.getTime() >= today.getTime()) return today;
  return pacificMidnightUtc(now, -1);
}

function nextProjectQuotaResumeAt(now = new Date()) {
  const sinceMidnight = now.getTime() - previousPacificMidnight(now).getTime();
  if (sinceMidnight >= 0 && sinceMidnight < POST_RESET_GRACE_MS) {
    return new Date(now.getTime() + POST_RESET_RETRY_MS);
  }
  return new Date(nextPacificMidnight(now).getTime() + PROJECT_RESUME_AFTER_MIDNIGHT_MS);
}

function errorBlob(err) {
  if (!err) return '';
  if (typeof err === 'string') return err;
  const nested = [];
  const lists = [err.errors, err.error && err.error.errors, err.response && err.response.data && err.response.data.error && err.response.data.error.errors];
  for (const list of lists) {
    if (!Array.isArray(list)) continue;
    for (const item of list) {
      if (!item) continue;
      nested.push(item.reason, item.message, item.domain);
    }
  }
  const responseError = err.response && err.response.data && err.response.data.error;
  return [
    err.code,
    err.errno,
    err.status,
    err.reason,
    err.message,
    err.error && err.error.message,
    responseError && responseError.message,
    responseError && responseError.status,
    ...nested,
    String(err),
  ].filter(Boolean).join(' ');
}

function extractUploadErrorDetails(err) {
  const details = {
    message: '',
    code: null,
    reason: null,
    status: null,
  };
  if (!err) return details;
  if (typeof err === 'string') {
    details.message = err;
    return details;
  }
  const first = (Array.isArray(err.errors) && err.errors[0])
    || (err.error && Array.isArray(err.error.errors) && err.error.errors[0])
    || (err.response && err.response.data && err.response.data.error && Array.isArray(err.response.data.error.errors) && err.response.data.error.errors[0])
    || null;
  details.reason = (first && first.reason) || err.reason || null;
  details.message = (first && first.message)
    || (err.response && err.response.data && err.response.data.error && err.response.data.error.message)
    || err.message
    || String(err);
  const code = err.code != null ? err.code : (err.status != null ? err.status : (err.response && err.response.status));
  details.code = code == null ? null : code;
  details.status = err.status || (err.response && err.response.status) || (typeof err.code === 'number' ? err.code : null);
  if (!details.reason) {
    const blob = errorBlob(err);
    const reasonMatch = blob.match(/\b(uploadLimitExceeded|quotaExceeded|rateLimitExceeded|dailyLimitExceeded|userRateLimitExceeded|forbidden|invalid_grant)\b/i);
    if (reasonMatch) details.reason = reasonMatch[1];
  }
  return details;
}

function classifyYoutubeUploadError(err) {
  const details = extractUploadErrorDetails(err);
  const blob = `${details.reason || ''} ${details.message || ''} ${errorBlob(err)}`;
  if (/invalid_grant/i.test(blob)) return 'auth';
  if (
    /uploadLimitExceeded/i.test(blob)
    || /exceeded the number of videos they may upload/i.test(blob)
    || /daily video upload limit/i.test(blob)
  ) {
    return 'channel_limit';
  }
  if (
    /quotaExceeded/i.test(blob)
    || /dailyLimitExceeded/i.test(blob)
    || /Video Uploads per day/i.test(blob)
    || /exceeded your quota/i.test(blob)
    || /quota metric ['"]Video Uploads/i.test(blob)
  ) {
    return 'project_quota';
  }
  if (
    /rateLimitExceeded|userRateLimitExceeded/i.test(blob)
    || /EPIPE|ECONNRESET|ENOTFOUND|ETIMEDOUT|EAI_AGAIN|ECONNREFUSED|socket hang up|network|timed? ?out|EHOSTUNREACH|ENETUNREACH|\b502\b|\b503\b|\b429\b/i.test(blob)
  ) {
    return 'transient';
  }
  return 'fatal';
}

function isQuotaOrLimitFailure(entry) {
  if (!entry) return false;
  const blob = [entry.error, entry.errorReason, entry.errorKind, entry.lastErrorKind].filter(Boolean).join(' ');
  if (!blob) return false;
  if (entry.errorKind === 'channel_limit' || entry.errorKind === 'project_quota' || entry.errorKind === 'quota') return true;
  return /quotaExceeded|uploadLimitExceeded|Video Uploads per day|exceeded your quota|exceeded the number of videos they may upload|daily video upload limit|gave up after \d+ retries:.*quota/i.test(blob);
}

function emptyChannelState() {
  return {
    paused: false,
    pauseReason: null,
    nextProbeAt: null,
    probeBackoffMs: CHANNEL_PROBE_INITIAL_MS,
    observedCap: null,
    lastSuccessAt: null,
    lastLimitAt: null,
    lastCapProbeAt: null,
    probing: false,
  };
}

function emptyUploadState() {
  const channels = {};
  for (const channel of CHANNELS) channels[channel] = emptyChannelState();
  return {
    version: YOUTUBE_SCHEDULE_VERSION,
    lastChannel: null,
    inFlight: null,
    project: {
      paused: false,
      pauseReason: null,
      pauseUntil: null,
      pacificDay: null,
      attempts: 0,
    },
    channels,
  };
}

function loadUploadState(raw) {
  const state = emptyUploadState();
  if (!raw || typeof raw !== 'object') {
    state.version = 0;
    return state;
  }
  state.version = Number(raw.version) || 0;
  state.lastChannel = raw.lastChannel || null;
  state.inFlight = raw.inFlight || null;
  if (raw.project && typeof raw.project === 'object') {
    state.project = { ...state.project, ...raw.project };
  }
  for (const channel of CHANNELS) {
    if (raw.channels && raw.channels[channel]) {
      state.channels[channel] = { ...emptyChannelState(), ...raw.channels[channel] };
    }
  }
  return state;
}

function refreshProjectDay(state, now = new Date()) {
  const day = pacificDayKey(now);
  if (state.project.pacificDay !== day) {
    state.project.pacificDay = day;
    state.project.attempts = 0;
    if (state.project.pauseUntil && new Date(state.project.pauseUntil) <= now) {
      state.project.paused = false;
      state.project.pauseReason = null;
      state.project.pauseUntil = null;
    }
  }
  if (state.project.paused && state.project.pauseUntil && new Date(state.project.pauseUntil) <= now) {
    state.project.paused = false;
    state.project.pauseReason = null;
    state.project.pauseUntil = null;
  }
  return state;
}

function effectiveChannelCap(channel, state) {
  const configured = configuredChannelCap(channel);
  const observed = state && state.channels && state.channels[normalizeChannel(channel)]
    ? state.channels[normalizeChannel(channel)].observedCap
    : null;
  if (observed && observed > 0) {
    if (channelCapIsExplicit(channel)) return Math.max(1, Math.min(configured, observed));
    return Math.max(1, observed);
  }
  return configured;
}

function channelSpacingMs(cap) {
  return Math.floor(ROLLING_WINDOW_MS / Math.max(1, cap));
}

function parseTime(value) {
  if (!value) return NaN;
  const ms = Date.parse(value);
  return Number.isNaN(ms) ? NaN : ms;
}

function successfulUploadsInWindow(schedule, channel, now = new Date(), windowMs = ROLLING_WINDOW_MS) {
  const target = normalizeChannel(channel);
  const cutoff = now.getTime() - windowMs;
  const stamps = [];
  for (const entry of Object.values(schedule || {})) {
    if (!entry || typeof entry !== 'object') continue;
    if (isTiktokChannel(entry.channel)) continue;
    if (normalizeChannel(entry.channel) !== target) continue;
    if (entry.status !== 'done') continue;
    const ts = parseTime(entry.ytDoneAt || entry.uploadStartedAt);
    if (!Number.isNaN(ts) && ts >= cutoff) stamps.push(ts);
  }
  stamps.sort((a, b) => a - b);
  return stamps;
}

function lastSuccessAt(schedule, channel) {
  const stamps = successfulUploadsInWindow(schedule, channel, new Date(8640000000000000), Number.POSITIVE_INFINITY);
  return stamps.length ? stamps[stamps.length - 1] : null;
}

function applyErrorDetails(entry, err, kind) {
  const details = extractUploadErrorDetails(err);
  entry.error = String(details.message || '').slice(0, 500);
  entry.errorReason = details.reason || null;
  entry.errorCode = details.code == null ? null : details.code;
  entry.errorKind = kind;
  return details;
}

function pauseProjectForQuota(state, err, now = new Date()) {
  refreshProjectDay(state, now);
  const resumeAt = nextProjectQuotaResumeAt(now);
  state.project.paused = true;
  state.project.pauseUntil = resumeAt.toISOString();
  const details = extractUploadErrorDetails(err);
  state.project.pauseReason = details.reason || 'quotaExceeded';
  state.project.lastError = String(details.message || '').slice(0, 500);
  state.project.lastErrorCode = details.code;
  return resumeAt;
}

function pauseChannelForLimit(state, channel, err, now = new Date(), successesInWindow = 0) {
  const key = normalizeChannel(channel);
  const current = state.channels[key] || emptyChannelState();
  const backoff = Math.min(CHANNEL_PROBE_MAX_MS, current.probeBackoffMs || CHANNEL_PROBE_INITIAL_MS);
  current.paused = true;
  current.pauseReason = 'uploadLimitExceeded';
  current.nextProbeAt = new Date(now.getTime() + backoff).toISOString();
  current.probeBackoffMs = Math.min(CHANNEL_PROBE_MAX_MS, backoff * 2);
  current.lastLimitAt = now.toISOString();
  current.probing = false;
  const cap = effectiveChannelCap(key, state);
  if (successesInWindow > 0 && successesInWindow < cap) {
    current.observedCap = successesInWindow;
  }
  const details = extractUploadErrorDetails(err);
  current.lastError = String(details.message || '').slice(0, 500);
  current.lastErrorReason = details.reason || 'uploadLimitExceeded';
  current.lastErrorCode = details.code;
  state.channels[key] = current;
  return new Date(current.nextProbeAt);
}

function noteChannelSuccess(state, channel, schedule, now = new Date()) {
  const key = normalizeChannel(channel);
  const current = state.channels[key] || emptyChannelState();
  current.paused = false;
  current.pauseReason = null;
  current.nextProbeAt = null;
  current.probeBackoffMs = CHANNEL_PROBE_INITIAL_MS;
  current.probing = false;
  current.lastSuccessAt = now.toISOString();
  const successes = successfulUploadsInWindow(schedule, key, now).length;
  const configured = configuredChannelCap(key);
  if (!current.observedCap) {
    if (successes > DEFAULT_CHANNEL_UPLOAD_CAP && !channelCapIsExplicit(key)) {
      current.observedCap = successes;
    }
  } else if (successes > current.observedCap) {
    current.observedCap = channelCapIsExplicit(key) ? Math.min(configured, successes) : successes;
  }
  if (current.lastCapProbeAt && successes >= (current.observedCap || configured)) {
    current.observedCap = channelCapIsExplicit(key) ? Math.min(configured, successes) : successes;
  }
  state.channels[key] = current;
  state.lastChannel = key;
}

function noteProjectAttempt(state, now = new Date()) {
  refreshProjectDay(state, now);
  state.project.attempts = (state.project.attempts || 0) + 1;
}

function projectIsPaused(state, now = new Date()) {
  refreshProjectDay(state, now);
  if ((state.project.attempts || 0) >= projectUploadCap()) return true;
  return !!(state.project.paused && state.project.pauseUntil && new Date(state.project.pauseUntil) > now);
}

function channelIsPaused(state, channel, now = new Date()) {
  const current = state.channels[normalizeChannel(channel)];
  if (!current || !current.paused) return false;
  if (current.nextProbeAt && new Date(current.nextProbeAt) <= now) return false;
  return true;
}

function channelReadyForProbe(state, channel, now = new Date()) {
  const current = state.channels[normalizeChannel(channel)];
  return !!(current && current.paused && current.nextProbeAt && new Date(current.nextProbeAt) <= now);
}

function clipIsDue(entry, now = new Date()) {
  if (!entry || entry.status !== 'pending') return false;
  if (isTiktokChannel(entry.channel)) return false;
  if (entry.scheduledAt && new Date(entry.scheduledAt) > now) return false;
  if (entry.retryAt && new Date(entry.retryAt) > now) return false;
  return true;
}

function pendingClipsForChannel(schedule, channel, now = new Date()) {
  const { clipBlockedForTopicFit, postingScore } = require('./topicFit');
  const target = normalizeChannel(channel);
  return Object.entries(schedule || {})
    .filter(([, entry]) => entry && normalizeChannel(entry.channel) === target && clipIsDue(entry, now))
    .filter(([, entry]) => !clipBlockedForTopicFit(entry))
    .sort((a, b) => {
      const scoreDelta = postingScore(b[1]) - postingScore(a[1]);
      if (scoreDelta) return scoreDelta;
      const aAt = a[1].scheduledAt || '';
      const bAt = b[1].scheduledAt || '';
      if (aAt !== bAt) return aAt.localeCompare(bAt);
      return (a[1].clipIndex || 0) - (b[1].clipIndex || 0);
    });
}

function channelCanUpload(schedule, state, channel, now = new Date()) {
  const key = normalizeChannel(channel);
  if (projectIsPaused(state, now)) return { ok: false, reason: 'project_paused' };
  if (channelIsPaused(state, key, now)) return { ok: false, reason: 'channel_paused' };

  const probing = channelReadyForProbe(state, key, now);
  const cap = effectiveChannelCap(key, state);
  const successes = successfulUploadsInWindow(schedule, key, now);
  const lastAt = successes.length ? successes[successes.length - 1] : parseTime(state.channels[key] && state.channels[key].lastSuccessAt);
  const spacing = channelSpacingMs(cap);

  if (!probing && successes.length >= cap) {
    const current = state.channels[key] || emptyChannelState();
    const lastProbe = parseTime(current.lastCapProbeAt);
    const canProbeCap = successes.length === cap
      && (Number.isNaN(lastProbe) || now.getTime() - lastProbe >= CAP_PROBE_INTERVAL_MS)
      && (!channelCapIsExplicit(key) || configuredChannelCap(key) > cap);
    if (!canProbeCap) return { ok: false, reason: 'channel_cap' };
  }

  if (!probing && !Number.isNaN(lastAt) && lastAt && now.getTime() - lastAt < spacing) {
    return { ok: false, reason: 'spacing' };
  }
  return { ok: true, probing, capProbe: !probing && successes.length >= cap };
}

function nextChannelOrder(lastChannel) {
  const start = lastChannel ? (CHANNELS.indexOf(normalizeChannel(lastChannel)) + 1) % CHANNELS.length : 0;
  return CHANNELS.map((_, idx) => CHANNELS[(start + idx) % CHANNELS.length]);
}

function pickNextYoutubeUpload(schedule, state, now = new Date(), { skipFilenames = new Set() } = {}) {
  refreshProjectDay(state, now);
  if (state.inFlight) return null;
  if (projectIsPaused(state, now)) return null;

  for (const channel of nextChannelOrder(state.lastChannel)) {
    const readiness = channelCanUpload(schedule, state, channel, now);
    if (!readiness.ok) continue;
    const due = pendingClipsForChannel(schedule, channel, now)
      .filter(([filename]) => !skipFilenames.has(filename));
    if (!due.length) continue;
    return {
      filename: due[0][0],
      entry: due[0][1],
      channel,
      probing: !!readiness.probing,
      capProbe: !!readiness.capProbe,
    };
  }
  return null;
}

function reviveQuotaFailures(schedule) {
  let revived = 0;
  for (const entry of Object.values(schedule || {})) {
    if (!entry || entry.status !== 'failed') continue;
    if (isTiktokChannel(entry.channel)) continue;
    if (!isQuotaOrLimitFailure(entry)) continue;
    entry.status = 'pending';
    entry.quotaDeferred = true;
    delete entry.retryAt;
    revived += 1;
  }
  return revived;
}

function isLegacyQuotaDeferral(entry) {
  if (!entry || entry.status !== 'pending') return false;
  if (entry.quotaDeferred) return true;
  return typeof entry.scheduledAt === 'string' && /T00:05:00(\.000)?Z$/.test(entry.scheduledAt);
}

function reschedulePendingUploads(schedule, state, now = new Date(), { allPending = false } = {}) {
  const resumeAt = projectIsPaused(state, now) && state.project.pauseUntil
    ? new Date(Math.max(now.getTime(), Date.parse(state.project.pauseUntil)))
    : now;
  let moved = 0;
  for (const channel of CHANNELS) {
    const pending = Object.entries(schedule || {})
      .filter(([, entry]) => entry && entry.status === 'pending' && !isTiktokChannel(entry.channel) && normalizeChannel(entry.channel) === channel)
      .filter(([, entry]) => allPending || isLegacyQuotaDeferral(entry))
      .sort((a, b) => {
        const aAt = a[1].scheduledAt || '';
        const bAt = b[1].scheduledAt || '';
        if (aAt !== bAt) return aAt.localeCompare(bAt);
        return (a[1].clipIndex || 0) - (b[1].clipIndex || 0);
      });
    if (!pending.length) continue;

    const cap = effectiveChannelCap(channel, state);
    const spacing = channelSpacingMs(cap);
    const successes = successfulUploadsInWindow(schedule, channel, now);
    let nextAt = resumeAt.getTime();
    if (successes.length) {
      nextAt = Math.max(nextAt, successes[successes.length - 1] + spacing);
    }
    if (successes.length >= cap) {
      nextAt = Math.max(nextAt, successes[0] + ROLLING_WINDOW_MS);
    }

    for (const [, entry] of pending) {
      entry.scheduledAt = new Date(nextAt).toISOString();
      delete entry.quotaDeferred;
      delete entry.retryAt;
      moved += 1;
      nextAt += spacing;
    }
  }
  return moved;
}

function migrateUploadSchedule(schedule, state, now = new Date()) {
  const revived = reviveQuotaFailures(schedule);
  const firstMigration = !state.version || state.version < YOUTUBE_SCHEDULE_VERSION;
  const moved = reschedulePendingUploads(schedule, state, now, { allPending: firstMigration });
  state.version = YOUTUBE_SCHEDULE_VERSION;
  return { revived, moved, firstMigration };
}

function healthYoutubePayload(state, schedule, now = new Date()) {
  refreshProjectDay(state, now);
  const channels = {};
  for (const channel of CHANNELS) {
    const current = state.channels[channel] || emptyChannelState();
    const successes = successfulUploadsInWindow(schedule, channel, now);
    channels[channel] = {
      paused: channelIsPaused(state, channel, now),
      probing: channelReadyForProbe(state, channel, now),
      pauseReason: current.paused ? (current.pauseReason || 'uploadLimitExceeded') : null,
      nextProbeAt: current.nextProbeAt || null,
      cap: effectiveChannelCap(channel, state),
      configuredCap: configuredChannelCap(channel),
      observedCap: current.observedCap || null,
      postedLast24h: successes.length,
      lastSuccessAt: current.lastSuccessAt || (successes.length ? new Date(successes[successes.length - 1]).toISOString() : null),
      lastError: current.lastError || null,
      lastErrorReason: current.lastErrorReason || null,
      lastErrorCode: current.lastErrorCode == null ? null : current.lastErrorCode,
    };
  }
  return {
    inFlight: state.inFlight || null,
    lastChannel: state.lastChannel || null,
    project: {
      paused: projectIsPaused(state, now),
      pauseReason: state.project.paused
        ? (state.project.pauseReason || 'quotaExceeded')
        : ((state.project.attempts || 0) >= projectUploadCap() ? 'local_project_cap' : null),
      pauseUntil: state.project.pauseUntil || null,
      pacificDay: state.project.pacificDay || pacificDayKey(now),
      attemptsToday: state.project.attempts || 0,
      cap: projectUploadCap(),
      lastError: state.project.lastError || null,
      lastErrorCode: state.project.lastErrorCode == null ? null : state.project.lastErrorCode,
      nextResetAt: nextPacificMidnight(now).toISOString(),
    },
    channels,
  };
}

module.exports = {
  PACIFIC_TZ,
  CHANNELS,
  isTiktokChannel,
  DEFAULT_CHANNEL_UPLOAD_CAP,
  DEFAULT_PROJECT_UPLOAD_CAP,
  CHANNEL_PROBE_INITIAL_MS,
  YOUTUBE_SCHEDULE_VERSION,
  UPLOAD_STATE_FILENAME,
  configuredChannelCap,
  projectUploadCap,
  pacificDayKey,
  pacificMidnightUtc,
  nextPacificMidnight,
  nextProjectQuotaResumeAt,
  extractUploadErrorDetails,
  classifyYoutubeUploadError,
  isQuotaOrLimitFailure,
  emptyUploadState,
  loadUploadState,
  refreshProjectDay,
  effectiveChannelCap,
  channelSpacingMs,
  successfulUploadsInWindow,
  applyErrorDetails,
  pauseProjectForQuota,
  pauseChannelForLimit,
  noteChannelSuccess,
  noteProjectAttempt,
  projectIsPaused,
  channelIsPaused,
  channelReadyForProbe,
  pickNextYoutubeUpload,
  reviveQuotaFailures,
  reschedulePendingUploads,
  migrateUploadSchedule,
  healthYoutubePayload,
};

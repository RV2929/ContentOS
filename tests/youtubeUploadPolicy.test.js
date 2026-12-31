'use strict';

const { describe, it, beforeEach, afterEach } = require('node:test');
const assert = require('node:assert/strict');
const {
  classifyYoutubeUploadError,
  extractUploadErrorDetails,
  nextProjectQuotaResumeAt,
  nextPacificMidnight,
  pacificDayKey,
  emptyUploadState,
  loadUploadState,
  pickNextYoutubeUpload,
  pauseChannelForLimit,
  pauseProjectForQuota,
  noteChannelSuccess,
  migrateUploadSchedule,
  reviveQuotaFailures,
  healthYoutubePayload,
  effectiveChannelCap,
  channelSpacingMs,
  configuredChannelCap,
} = require('../dashboard/lib/youtubeUploadPolicy');
const { applyTransientRetry } = require('../dashboard/lib/schedulerLogic');

const ENV_KEYS = [
  'YT_DAILY_CAP',
  'DAILY_UPLOAD_CAP',
  'DAILY_CAP_YT',
  'YT_DAILY_CAP_PODCAST',
  'YT_DAILY_CAP_MINDDECODED',
  'YT_DAILY_CAP_FOUNDERS',
  'YT_PROJECT_DAILY_CAP',
];

function clearCapEnv() {
  for (const key of ENV_KEYS) delete process.env[key];
}

describe('YouTube error classification', () => {
  it('separates channel upload limits from project quota', () => {
    assert.equal(
      classifyYoutubeUploadError({
        code: 400,
        errors: [{ reason: 'uploadLimitExceeded', message: 'The user has exceeded the number of videos they may upload.' }],
      }),
      'channel_limit',
    );
    assert.equal(
      classifyYoutubeUploadError({
        code: 403,
        errors: [{ reason: 'quotaExceeded', message: 'The request cannot be completed because you have exceeded your quota.' }],
      }),
      'project_quota',
    );
    assert.equal(
      classifyYoutubeUploadError({
        code: 429,
        message: "Quota exceeded for quota metric 'Video Uploads' and limit 'Video Uploads per day' of service 'youtube.googleapis.com' for consumer 'project_number:175998080082'.",
      }),
      'project_quota',
    );
  });

  it('retries only genuine rate-limit and network errors', () => {
    assert.equal(classifyYoutubeUploadError({ code: 429, errors: [{ reason: 'rateLimitExceeded', message: 'Rate Limit Exceeded' }] }), 'transient');
    assert.equal(classifyYoutubeUploadError({ code: 'ECONNRESET', message: 'read ECONNRESET' }), 'transient');
    assert.equal(classifyYoutubeUploadError({ message: 'invalid_grant' }), 'auth');
  });

  it('keeps original YouTube codes and reasons', () => {
    const details = extractUploadErrorDetails({
      code: 400,
      errors: [{ reason: 'uploadLimitExceeded', message: 'The user has exceeded the number of videos they may upload.' }],
    });
    assert.equal(details.reason, 'uploadLimitExceeded');
    assert.equal(details.code, 400);
    assert.match(details.message, /exceeded the number of videos/);
  });
});

describe('Pacific quota reset', () => {
  it('uses America/Los_Angeles instead of a fixed UTC hour', () => {
    const winterNow = new Date('2026-12-31T07:40:00Z'); // 30 Dec 23:40 PST
    assert.equal(pacificDayKey(winterNow), '2026-12-30');
    assert.equal(nextPacificMidnight(winterNow).toISOString(), '2026-12-31T08:00:00.000Z');
    assert.equal(nextProjectQuotaResumeAt(winterNow).toISOString(), '2026-12-31T08:05:00.000Z');

    const summerNow = new Date('2026-07-15T12:00:00Z'); // 15 Jul 05:00 PDT
    assert.equal(nextPacificMidnight(summerNow).toISOString(), '2026-07-16T07:00:00.000Z');
    assert.equal(nextProjectQuotaResumeAt(summerNow).toISOString(), '2026-07-16T07:05:00.000Z');
  });

  it('does not skip a whole day when quota fails just after midnight Pacific', () => {
    const justAfterReset = new Date('2026-12-31T08:01:00Z'); // 00:01 PST
    const resume = nextProjectQuotaResumeAt(justAfterReset);
    assert.equal(resume.toISOString(), '2026-12-31T08:16:00.000Z');
  });
});

describe('channel and project pauses', () => {
  beforeEach(clearCapEnv);
  afterEach(clearCapEnv);

  it('pauses one channel and later allows a single probe', () => {
    const state = emptyUploadState();
    const now = new Date('2026-12-31T10:48:00Z');
    const nextProbe = pauseChannelForLimit(state, 'podcast', {
      code: 400,
      errors: [{ reason: 'uploadLimitExceeded', message: 'limit' }],
    }, now, 10);
    assert.equal(state.channels.podcast.paused, true);
    assert.equal(state.channels.minddecoded.paused, false);
    assert.equal(nextProbe.toISOString(), '2026-12-31T11:33:00.000Z');

    const schedule = {
      'pod.mp4': { status: 'pending', channel: 'podcast', scheduledAt: '2026-12-31T10:00:00Z' },
      'mind.mp4': { status: 'pending', channel: 'minddecoded', scheduledAt: '2026-12-31T10:00:00Z' },
    };
    const duringPause = pickNextYoutubeUpload(schedule, state, new Date('2026-12-31T11:00:00Z'));
    assert.equal(duringPause.filename, 'mind.mp4');

    const probe = pickNextYoutubeUpload(schedule, state, new Date('2026-12-31T11:33:00Z'));
    assert.equal(probe.filename, 'pod.mp4');
    assert.equal(probe.probing, true);
  });

  it('pauses every channel after project quotaExceeded', () => {
    const state = emptyUploadState();
    const now = new Date('2026-12-30T18:00:00Z');
    pauseProjectForQuota(state, {
      code: 403,
      errors: [{ reason: 'quotaExceeded', message: 'quota' }],
    }, now);
    const schedule = {
      'pod.mp4': { status: 'pending', channel: 'podcast', scheduledAt: '2026-12-30T17:00:00Z' },
    };
    assert.equal(pickNextYoutubeUpload(schedule, state, now), null);
    const health = healthYoutubePayload(state, schedule, now);
    assert.equal(health.project.paused, true);
    assert.equal(health.project.pauseUntil, '2026-12-31T08:05:00.000Z');
  });
});

describe('fair sequential picking', () => {
  beforeEach(clearCapEnv);
  afterEach(clearCapEnv);

  it('rotates across channels instead of draining the first record set', () => {
    const state = emptyUploadState();
    const schedule = {
      'pod1.mp4': { status: 'pending', channel: 'podcast', scheduledAt: '2026-12-31T08:00:00Z' },
      'pod2.mp4': { status: 'pending', channel: 'podcast', scheduledAt: '2026-12-31T08:01:00Z' },
      'mind1.mp4': { status: 'pending', channel: 'minddecoded', scheduledAt: '2026-12-31T08:00:00Z' },
      'found1.mp4': { status: 'pending', channel: 'founders', scheduledAt: '2026-12-31T08:00:00Z' },
    };
    const first = pickNextYoutubeUpload(schedule, state, new Date('2026-12-31T09:00:00Z'));
    assert.equal(first.channel, 'podcast');
    noteChannelSuccess(state, 'podcast', schedule, new Date('2026-12-31T09:00:00Z'));
    schedule['pod1.mp4'].status = 'done';
    schedule['pod1.mp4'].ytDoneAt = '2026-12-31T09:00:00Z';

    const second = pickNextYoutubeUpload(schedule, state, new Date('2026-12-31T09:01:00Z'));
    assert.equal(second.channel, 'minddecoded');
    noteChannelSuccess(state, 'minddecoded', schedule, new Date('2026-12-31T09:01:00Z'));
    schedule['mind1.mp4'].status = 'done';
    schedule['mind1.mp4'].ytDoneAt = '2026-12-31T09:01:00Z';

    const third = pickNextYoutubeUpload(schedule, state, new Date('2026-12-31T09:02:00Z'));
    assert.equal(third.channel, 'founders');
  });

  it('never picks TikTok Speed clips for YouTube upload', () => {
    const state = emptyUploadState();
    const schedule = {
      'speed.mp4': { status: 'pending', channel: 'tiktok', scheduledAt: '2026-12-31T08:00:00Z' },
      'pod.mp4': { status: 'pending', channel: 'podcast', scheduledAt: '2026-12-31T08:00:00Z' },
    };
    const picked = pickNextYoutubeUpload(schedule, state, new Date('2026-12-31T09:00:00Z'));
    assert.equal(picked.filename, 'pod.mp4');
    assert.equal(picked.channel, 'podcast');
    const onlySpeed = pickNextYoutubeUpload(
      { 'speed.mp4': schedule['speed.mp4'] },
      emptyUploadState(),
      new Date('2026-12-31T09:00:00Z'),
    );
    assert.equal(onlySpeed, null);
  });

  it('spaces a channel instead of posting the next overdue clip immediately', () => {
    const state = emptyUploadState();
    const schedule = {
      'pod1.mp4': { status: 'done', channel: 'podcast', ytDoneAt: '2026-12-31T09:00:00Z' },
      'pod2.mp4': { status: 'pending', channel: 'podcast', scheduledAt: '2026-12-31T08:00:00Z' },
    };
    state.lastChannel = 'founders';
    const tooSoon = pickNextYoutubeUpload(schedule, state, new Date('2026-12-31T09:30:00Z'));
    assert.equal(tooSoon, null);
    const later = pickNextYoutubeUpload(schedule, state, new Date('2026-12-31T11:24:00Z'));
    assert.equal(later.filename, 'pod2.mp4');
    assert.equal(channelSpacingMs(10), 144 * 60 * 1000);
  });
});

describe('caps and migration', () => {
  beforeEach(clearCapEnv);
  afterEach(clearCapEnv);

  it('defaults to 10 and honors per-channel overrides', () => {
    assert.equal(configuredChannelCap('podcast'), 10);
    process.env.YT_DAILY_CAP_FOUNDERS = '6';
    assert.equal(configuredChannelCap('founders'), 6);
    assert.equal(configuredChannelCap('streamers'), 6);
  });

  it('adapts the working cap when the observed channel limit changes', () => {
    const state = emptyUploadState();
    state.channels.podcast.observedCap = 8;
    assert.equal(effectiveChannelCap('podcast', state), 8);
    state.channels.podcast.observedCap = 12;
    assert.equal(effectiveChannelCap('podcast', state), 12);
    process.env.YT_DAILY_CAP = '10';
    assert.equal(effectiveChannelCap('podcast', state), 10);
  });

  it('revives quota failures and respreads deferred clips', () => {
    const state = loadUploadState(null);
    const schedule = {
      'failed.mp4': {
        status: 'failed',
        channel: 'podcast',
        error: "gave up after 5 retries: Quota exceeded for quota metric 'Video Uploads' and limit 'Video Uploads per day'",
        scheduledAt: '2026-12-31T00:05:00.000Z',
      },
      'deferred.mp4': {
        status: 'pending',
        channel: 'minddecoded',
        quotaDeferred: true,
        scheduledAt: '2027-01-01T00:05:00.000Z',
      },
      'other.mp4': {
        status: 'pending',
        channel: 'founders',
        quotaDeferred: true,
        scheduledAt: '2027-01-01T00:05:00.000Z',
      },
    };
    const now = new Date('2026-12-31T08:10:00Z');
    assert.equal(reviveQuotaFailures(schedule), 1);
    assert.equal(schedule['failed.mp4'].status, 'pending');

    const result = migrateUploadSchedule(schedule, state, now);
    assert.equal(result.revived, 0);
    assert.ok(result.moved >= 3);
    assert.equal(schedule['deferred.mp4'].quotaDeferred, undefined);
    assert.ok(schedule['deferred.mp4'].scheduledAt < '2027-01-01T00:05:00.000Z');
    assert.ok(schedule['failed.mp4'].scheduledAt.startsWith('2026-12-31'));
    assert.equal(state.version, 2);
  });

  it('never marks quota errors permanently failed after retries', () => {
    const entry = { status: 'uploading', retryCount: 5 };
    const result = applyTransientRetry(
      entry,
      "Quota exceeded for quota metric 'Video Uploads' and limit 'Video Uploads per day'",
      new Date('2026-12-31T00:00:00Z'),
    );
    assert.equal(result, 'retry');
    assert.equal(entry.status, 'pending');
  });
});

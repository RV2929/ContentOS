'use strict';

const { describe, it } = require('node:test');
const assert = require('node:assert/strict');
const {
  classifyUploadError,
  recoverStuckSchedule,
  deferChannelUntilTomorrow,
  applyTransientRetry,
  instagramReady,
  resolveRetryAccountId,
  resolveAccountIdForChannel,
  shouldDeleteClip,
  normalizeChannel,
  accountIdForChannel,
  isTiktokChannel,
  DEFAULT_YOUTUBE_ACCOUNTS,
  dailyYoutubeCap,
} = require('../dashboard/lib/schedulerLogic');

describe('classifyUploadError', () => {
  it('retries transient network errors', () => {
    assert.equal(classifyUploadError({ code: 'EPIPE', message: 'write EPIPE' }), 'transient');
    assert.equal(classifyUploadError({ code: 'ECONNRESET', message: 'read ECONNRESET' }), 'transient');
    assert.equal(classifyUploadError({ message: 'getaddrinfo ENOTFOUND oauth2.googleapis.com' }), 'transient');
    assert.equal(classifyUploadError({ message: 'request timeout' }), 'transient');
  });

  it('detects quota and auth failures', () => {
    assert.equal(
      classifyUploadError({ message: 'The user has exceeded the number of videos they may upload.' }),
      'quota',
    );
    assert.equal(
      classifyUploadError({
        code: 403,
        errors: [{ reason: 'quotaExceeded', message: "Quota exceeded for quota metric 'Video Uploads' and limit 'Video Uploads per day'" }],
      }),
      'project_quota',
    );
    assert.equal(classifyUploadError({ message: 'invalid_grant' }), 'auth');
  });
});

describe('recoverStuckSchedule', () => {
  it('resets uploading entries to pending', () => {
    const schedule = {
      'a.mp4': { status: 'uploading', uploadStartedAt: '2026-01-01T00:00:00Z' },
      'b.mp4': { status: 'done', bufferStatus: 'uploading' },
      'c.mp4': { status: 'pending' },
    };
    const { changed } = recoverStuckSchedule(schedule);
    assert.equal(changed, true);
    assert.equal(schedule['a.mp4'].status, 'pending');
    assert.equal(schedule['b.mp4'].bufferStatus, 'pending');
    assert.equal(schedule['c.mp4'].status, 'pending');
  });
});

describe('quota deferral', () => {
  it('moves remaining pending clips for that channel to tomorrow', () => {
    const now = new Date('2026-12-26T15:00:00Z');
    const schedule = {
      'pod.mp4': { status: 'pending', channel: 'podcast' },
      'foot.mp4': { status: 'pending', channel: 'football' },
    };
    const n = deferChannelUntilTomorrow(schedule, 'podcast', now);
    assert.equal(n, 1);
    assert.equal(schedule['pod.mp4'].quotaDeferred, true);
    assert.ok(schedule['pod.mp4'].scheduledAt.startsWith('2026-12-27'));
    assert.equal(schedule['foot.mp4'].status, 'pending');
    assert.equal(schedule['foot.mp4'].quotaDeferred, undefined);
  });
});

describe('transient retry', () => {
  it('keeps the clip pending with backoff instead of failing immediately', () => {
    const entry = { status: 'uploading' };
    const result = applyTransientRetry(entry, 'write EPIPE', new Date('2026-12-26T00:00:00Z'));
    assert.equal(result, 'retry');
    assert.equal(entry.status, 'pending');
    assert.equal(entry.retryCount, 1);
    assert.ok(entry.retryAt);
  });
});

describe('instagram independence', () => {
  it('posts even when YouTube already started or failed', () => {
    const now = new Date('2026-12-26T12:00:00Z');
    assert.equal(instagramReady({ status: 'uploading', scheduledAt: '2026-12-26T11:00:00Z', bufferStatus: 'pending' }, now), true);
    assert.equal(instagramReady({ status: 'failed', scheduledAt: '2026-12-26T11:00:00Z', bufferStatus: 'pending' }, now), true);
    assert.equal(instagramReady({ status: 'done', scheduledAt: '2026-12-26T11:00:00Z', bufferStatus: 'done' }, now), false);
  });
});

describe('retry routing', () => {
  it('uses the clip channel account', () => {
    assert.equal(resolveRetryAccountId({ channel: 'football' }), 'yo-1783518807860');
    assert.equal(resolveRetryAccountId({ channel: 'streamers' }), 'yo-1783880594361');
    assert.equal(resolveRetryAccountId({ channel: 'podcast' }), 'yo-1782235160731');
    assert.equal(resolveRetryAccountId({ channel: 'minddecoded' }), 'yo-1783518807860');
    assert.equal(resolveRetryAccountId({ channel: 'founders' }), 'yo-1783880594361');
  });
});

describe('channel routing', () => {
  it('canonicalizes rebranded keys and legacy aliases', () => {
    assert.equal(normalizeChannel('podcast'), 'podcast');
    assert.equal(normalizeChannel('minddecoded'), 'minddecoded');
    assert.equal(normalizeChannel('football'), 'minddecoded');
    assert.equal(normalizeChannel('founders'), 'founders');
    assert.equal(normalizeChannel('streamers'), 'founders');
    assert.equal(normalizeChannel('unknown'), 'podcast');
    assert.equal(normalizeChannel('tiktok'), 'tiktok');
    assert.equal(accountIdForChannel('tiktok'), null);
  });

  it('maps each channel onto the matching rebranded YouTube account', () => {
    assert.equal(accountIdForChannel('podcast'), 'yo-1782235160731');
    assert.equal(accountIdForChannel('minddecoded'), 'yo-1783518807860');
    assert.equal(accountIdForChannel('football'), 'yo-1783518807860');
    assert.equal(accountIdForChannel('founders'), 'yo-1783880594361');
    assert.equal(accountIdForChannel('streamers'), 'yo-1783880594361');
    assert.deepEqual(
      DEFAULT_YOUTUBE_ACCOUNTS.map(a => [a.id, a.name]),
      [
        ['yo-1782235160731', 'Clipperz29'],
        ['yo-1783518807860', 'MindDecoded29'],
        ['yo-1783880594361', 'Founders29x'],
      ],
    );
  });

  it('falls back to a connected legacy yt-1 account', () => {
    assert.equal(resolveAccountIdForChannel('podcast', ['yt-1']), 'yt-1');
    assert.equal(resolveAccountIdForChannel('minddecoded', ['yt-1']), 'yt-1');
    assert.equal(
      resolveAccountIdForChannel('founders', ['yo-1783880594361', 'yt-1']),
      'yo-1783880594361',
    );
  });
});

describe('daily YouTube cap', () => {
  it('defaults to 10 uploads per channel per day', () => {
    const previous = {
      YT_DAILY_CAP: process.env.YT_DAILY_CAP,
      DAILY_UPLOAD_CAP: process.env.DAILY_UPLOAD_CAP,
      DAILY_CAP_YT: process.env.DAILY_CAP_YT,
      YT_DAILY_CAP_PODCAST: process.env.YT_DAILY_CAP_PODCAST,
    };
    delete process.env.YT_DAILY_CAP;
    delete process.env.DAILY_UPLOAD_CAP;
    delete process.env.DAILY_CAP_YT;
    delete process.env.YT_DAILY_CAP_PODCAST;
    try {
      assert.equal(dailyYoutubeCap(), 10);
    } finally {
      for (const [key, value] of Object.entries(previous)) {
        if (value == null) delete process.env[key];
        else process.env[key] = value;
      }
    }
  });

  it('honors YT_DAILY_CAP and DAILY_UPLOAD_CAP', () => {
    const previousYt = process.env.YT_DAILY_CAP;
    const previousUpload = process.env.DAILY_UPLOAD_CAP;
    try {
      process.env.YT_DAILY_CAP = '8';
      delete process.env.DAILY_UPLOAD_CAP;
      assert.equal(dailyYoutubeCap(), 8);
      delete process.env.YT_DAILY_CAP;
      process.env.DAILY_UPLOAD_CAP = '14';
      assert.equal(dailyYoutubeCap(), 14);
    } finally {
      if (previousYt == null) delete process.env.YT_DAILY_CAP;
      else process.env.YT_DAILY_CAP = previousYt;
      if (previousUpload == null) delete process.env.DAILY_UPLOAD_CAP;
      else process.env.DAILY_UPLOAD_CAP = previousUpload;
    }
  });
});

describe('clip cleanup', () => {
  it('deletes podcast clips only after YouTube and Instagram succeed', () => {
    assert.equal(shouldDeleteClip({ status: 'done', channel: 'podcast', bufferStatus: 'pending' }), false);
    assert.equal(shouldDeleteClip({ status: 'done', channel: 'podcast', bufferStatus: 'done' }), true);
    assert.equal(shouldDeleteClip({ status: 'done', channel: 'football' }), true);
    assert.equal(shouldDeleteClip({ status: 'done', channel: 'minddecoded' }), true);
    assert.equal(shouldDeleteClip({ status: 'done', channel: 'founders' }), true);
  });

  it('deletes YouTube-posted podcast clips when Instagram is not connected', () => {
    assert.equal(shouldDeleteClip(
      { status: 'done', channel: 'podcast', bufferStatus: 'pending' },
      { instagramEnabled: false },
    ), true);
    assert.equal(shouldDeleteClip(
      { status: 'pending', channel: 'podcast' },
      { instagramEnabled: false },
    ), false);
  });
});

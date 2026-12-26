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
  shouldDeleteClip,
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
  });
});

describe('clip cleanup', () => {
  it('deletes podcast clips only after YouTube and Instagram succeed', () => {
    assert.equal(shouldDeleteClip({ status: 'done', channel: 'podcast', bufferStatus: 'pending' }), false);
    assert.equal(shouldDeleteClip({ status: 'done', channel: 'podcast', bufferStatus: 'done' }), true);
    assert.equal(shouldDeleteClip({ status: 'done', channel: 'football' }), true);
  });
});

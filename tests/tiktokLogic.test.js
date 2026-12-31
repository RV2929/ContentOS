'use strict';

const { describe, it } = require('node:test');
const assert = require('node:assert/strict');
const {
  normalizeChannel,
  accountIdForChannel,
  resolveAccountIdForChannel,
  shouldDeleteClip,
  isTiktokChannel,
} = require('../dashboard/lib/schedulerLogic');
const { pickNextQueuedItem } = require('../dashboard/lib/queuePick');
const {
  dailyCapForWarmupDay,
  canPublishTiktokNow,
  canStartTiktokWork,
  youtubeUploadAllowed,
  instagramUploadAllowed,
  tiktokPublishEnabled,
} = require('../dashboard/lib/tiktokLogic');

describe('tiktok channel routing', () => {
  it('keeps Speed clips off the podcast fallback and YouTube accounts', () => {
    assert.equal(normalizeChannel('tiktok'), 'tiktok');
    assert.equal(normalizeChannel('yteditsss_'), 'tiktok');
    assert.equal(normalizeChannel('unknown'), 'podcast');
    assert.equal(accountIdForChannel('tiktok'), null);
    assert.equal(resolveAccountIdForChannel('tiktok', ['yt-1', 'yo-1782235160731']), null);
    assert.equal(isTiktokChannel('speed'), true);
    assert.equal(youtubeUploadAllowed({ channel: 'tiktok' }), false);
    assert.equal(instagramUploadAllowed({ channel: 'tiktok' }), false);
    assert.equal(youtubeUploadAllowed({ channel: 'podcast' }), true);
  });

  it('lets the small TikTok channel take a turn in the shared queue', () => {
    const queue = [
      { id: 'p1', status: 'queued', channel: 'podcast' },
      { id: 't1', status: 'queued', channel: 'tiktok' },
    ];
    assert.equal(pickNextQueuedItem(queue, 'founders').id, 't1');
    assert.equal(pickNextQueuedItem(queue, 'tiktok').id, 'p1');
  });
});

describe('tiktok warmup and disk', () => {
  it('ramps posts across two weeks', () => {
    assert.equal(dailyCapForWarmupDay(1), 3);
    assert.equal(dailyCapForWarmupDay(4), 4);
    assert.equal(dailyCapForWarmupDay(8), 6);
    assert.equal(dailyCapForWarmupDay(11), 8);
    assert.equal(dailyCapForWarmupDay(15), 10);
  });

  it('does not burst after a recent post', () => {
    const startedAt = '2026-12-20T08:00:00.000Z';
    const now = new Date('2026-12-20T18:00:00.000Z');
    const schedule = {
      'a.mp4': { channel: 'tiktok', status: 'done', tiktokDoneAt: '2026-12-20T17:50:00.000Z' },
    };
    assert.equal(canPublishTiktokNow(schedule, { startedAt, now }).ok, false);
  });

  it('refuses work that would exceed the 10-clip or 230 MB ceilings', () => {
    assert.equal(canStartTiktokWork({
      freeBytes: 2 * 1024 * 1024 * 1024,
      tiktokBytes: 10 * 1024 * 1024,
      finishedUnposted: 10,
    }).ok, false);
    assert.equal(canStartTiktokWork({
      freeBytes: 2 * 1024 * 1024 * 1024,
      tiktokBytes: 200 * 1024 * 1024,
      finishedUnposted: 1,
    }).ok, false);
    assert.equal(canStartTiktokWork({
      freeBytes: Math.floor(1.2 * 1024 * 1024 * 1024),
      tiktokBytes: 10 * 1024 * 1024,
      finishedUnposted: 0,
    }).ok, true);
  });

  it('deletes TikTok clips only after confirmed publication', () => {
    assert.equal(shouldDeleteClip({ status: 'pending', channel: 'tiktok' }), false);
    assert.equal(shouldDeleteClip({ status: 'sample', channel: 'tiktok' }), false);
    assert.equal(shouldDeleteClip({ status: 'done', channel: 'tiktok' }), true);
    assert.equal(shouldDeleteClip({ status: 'failed', channel: 'tiktok' }), false);
  });

  it('keeps publishing disabled unless the env switch is on', () => {
    const previous = process.env.TIKTOK_PUBLISH_ENABLED;
    delete process.env.TIKTOK_PUBLISH_ENABLED;
    try {
      assert.equal(tiktokPublishEnabled(), false);
    } finally {
      if (previous == null) delete process.env.TIKTOK_PUBLISH_ENABLED;
      else process.env.TIKTOK_PUBLISH_ENABLED = previous;
    }
  });
});

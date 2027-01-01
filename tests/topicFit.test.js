'use strict';

const { describe, it } = require('node:test');
const assert = require('node:assert/strict');
const { decideTopicFit, healthTopicFitPayload, clipBlockedForTopicFit } = require('../dashboard/lib/topicFit');
const { followLineFor, watermarkTextFor, displayNameFor } = require('../dashboard/lib/channelBranding');
const { pickNextYoutubeUpload, emptyUploadState } = require('../dashboard/lib/youtubeUploadPolicy');

describe('channel branding', () => {
  it('uses Founders29x and per-channel handles', () => {
    assert.equal(displayNameFor('founders'), 'Founders29x');
    assert.equal(watermarkTextFor('founders'), '@Founders29x');
    assert.equal(watermarkTextFor('minddecoded'), '@MindDecoded29x');
    assert.equal(followLineFor('founders'), 'Follow @Founders29x for daily clips');
    assert.equal(followLineFor('minddecoded'), 'Follow @MindDecoded29x for daily clips');
    assert.equal(followLineFor('podcast'), 'Follow @Clipperz29 for daily clips');
  });
});

describe('topic fit posting', () => {
  it('holds clear off-topic founders clips and prefers stronger on-topic clips', () => {
    const sheridan = decideTopicFit('Taylor Sheridan Yellowstone interview', 'founders');
    assert.equal(sheridan.hold, true);

    const state = emptyUploadState();
    const schedule = {
      'weak.mp4': {
        status: 'pending',
        channel: 'podcast',
        scheduledAt: '2026-12-31T08:00:00Z',
        topicFitScore: 1,
        title: 'Old story',
      },
      'strong.mp4': {
        status: 'pending',
        channel: 'podcast',
        scheduledAt: '2026-12-31T08:10:00Z',
        topicFitScore: 8,
        title: 'UFC rivalry',
      },
      'held.mp4': {
        status: 'pending',
        channel: 'podcast',
        scheduledAt: '2026-12-31T07:00:00Z',
        topicFitHold: true,
        topicFitScore: 9,
        title: 'Premier League football',
      },
    };
    const picked = pickNextYoutubeUpload(schedule, state, new Date('2026-12-31T09:00:00Z'));
    assert.equal(picked.filename, 'strong.mp4');
    assert.equal(clipBlockedForTopicFit(schedule['held.mp4']), true);
  });

  it('exposes held and pending topic-fit counts per channel', () => {
    const payload = healthTopicFitPayload({
      'a.mp4': { status: 'pending', channel: 'founders', topicFitHold: true, topicFitVersion: 1, description: '#Shorts #founders' },
      'b.mp4': { status: 'pending', channel: 'founders', topicFitHold: false, topicFitScore: 6, topicFitVersion: 1, description: 'A founder explains the raise.' },
      'c.mp4': { status: 'pending', channel: 'podcast', topicFitScore: 4, topicFitVersion: 1, description: 'A fighter talks about discipline in the gym tonight.' },
      'd.mp4': { status: 'done', channel: 'founders', videoId: 'xyz' },
    });
    assert.equal(payload.topicFit.channels.founders.pending, 2);
    assert.equal(payload.topicFit.channels.founders.held, 1);
    assert.equal(payload.topicFit.channels.founders.onTopic, 1);
    assert.equal(payload.topicFit.channels.founders.missingDescription, 1);
    assert.equal(payload.topicFit.channels.podcast.pending, 1);
    assert.equal(payload.topicFit.channels.minddecoded.pending, 0);
  });
});

'use strict';

const { describe, it } = require('node:test');
const assert = require('node:assert/strict');
const { clipBlockedForMetadataReview } = require('../dashboard/lib/metadataGuard');

describe('pending clip metadata review gate', () => {
  it('blocks unreviewed pending clips and flagged hooks', () => {
    assert.equal(clipBlockedForMetadataReview({ status: 'pending', channel: 'founders' }), true);
    assert.equal(clipBlockedForMetadataReview({
      status: 'pending',
      metadataReviewedAt: '2027-01-01T00:00:00Z',
      metadataGuardVersion: 1,
      hookNeedsReview: true,
    }), true);
  });

  it('allows reviewed pending clips and ignores published clips', () => {
    assert.equal(clipBlockedForMetadataReview({
      status: 'pending',
      metadataReviewedAt: '2027-01-01T00:00:00Z',
      metadataGuardVersion: 1,
      hookNeedsReview: false,
    }), false);
    assert.equal(clipBlockedForMetadataReview({
      status: 'done',
      videoId: 'abc',
      title: 'Warren Buffett Dies at 96',
    }), false);
  });
});

'use strict';

const { describe, it } = require('node:test');
const assert = require('node:assert/strict');
const { extractVideoId, findDuplicateQueueItem } = require('../dashboard/lib/queueGuard');

describe('duplicate URL guard', () => {
  it('extracts ids from common YouTube URL shapes', () => {
    assert.equal(extractVideoId('https://youtu.be/abc123XYZ00'), 'abc123XYZ00');
    assert.equal(extractVideoId('https://www.youtube.com/watch?v=abc123XYZ00'), 'abc123XYZ00');
    assert.equal(extractVideoId('https://youtube.com/shorts/abc123XYZ00'), 'abc123XYZ00');
  });

  it('rejects a URL that is already queued or done', () => {
    const queue = {
      queue: [
        { id: '1', url: 'https://youtu.be/abc123XYZ00', status: 'done' },
        { id: '2', url: 'https://youtu.be/failedVideo1', status: 'failed' },
      ],
    };
    const dup = findDuplicateQueueItem(queue, 'https://www.youtube.com/watch?v=abc123XYZ00');
    assert.equal(dup.id, '1');
    assert.equal(findDuplicateQueueItem(queue, 'https://youtu.be/failedVideo1'), null);
    assert.equal(findDuplicateQueueItem(queue, 'https://youtu.be/brandNewVid'), null);
  });
});

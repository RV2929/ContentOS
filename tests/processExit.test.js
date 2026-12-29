'use strict';

const { describe, it } = require('node:test');
const assert = require('node:assert/strict');
const { formatProcessExit, isRetryableProcessFailure } = require('../dashboard/lib/processExit');
const { pickNextQueuedItem, shouldRetryQueueItem } = require('../dashboard/lib/queuePick');

describe('formatProcessExit', () => {
  it('records the exit signal when the child is killed', () => {
    assert.equal(formatProcessExit(null, 'SIGKILL', ''), 'exited null (signal SIGKILL)');
  });

  it('keeps stderr when the process exits with a normal error', () => {
    assert.equal(formatProcessExit(1, null, 'decode failed\n'), 'decode failed');
  });
});

describe('queue retry', () => {
  it('retries a signal kill once', () => {
    assert.equal(isRetryableProcessFailure(null, 'SIGKILL', 'exited null (signal SIGKILL)'), true);
    assert.equal(shouldRetryQueueItem({ retryCount: 0 }, null, 'SIGKILL', 'exited null (signal SIGKILL)'), true);
    assert.equal(shouldRetryQueueItem({ retryCount: 1 }, null, 'SIGKILL', 'exited null (signal SIGKILL)'), false);
  });

  it('does not retry a normal pipeline error', () => {
    assert.equal(isRetryableProcessFailure(1, null, 'FFmpeg audio decode failed'), false);
    assert.equal(shouldRetryQueueItem({ retryCount: 0 }, 1, null, 'FFmpeg audio decode failed'), false);
  });
});

describe('fair channel queue', () => {
  it('rotates to another waiting channel after a job finishes', () => {
    const queue = [
      { id: 'p1', status: 'queued', channel: 'podcast' },
      { id: 'p2', status: 'queued', channel: 'podcast' },
      { id: 'm1', status: 'queued', channel: 'minddecoded' },
      { id: 'f1', status: 'queued', channel: 'founders' },
    ];
    assert.equal(pickNextQueuedItem(queue, null).id, 'p1');
    assert.equal(pickNextQueuedItem(queue, 'podcast').id, 'm1');
    assert.equal(pickNextQueuedItem(queue, 'minddecoded').id, 'f1');
    assert.equal(pickNextQueuedItem(queue, 'founders').id, 'p1');
  });

  it('stays FIFO when only one channel is waiting', () => {
    const queue = [
      { id: 'p1', status: 'queued', channel: 'podcast' },
      { id: 'p2', status: 'queued', channel: 'podcast' },
    ];
    assert.equal(pickNextQueuedItem(queue, 'podcast').id, 'p1');
  });
});
